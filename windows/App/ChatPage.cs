using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Настройки чата в боте: то же, что ⚙️ в Telegram. Сначала черновик, в бот — по «Сохранить» и только изменённое.</summary>
public class ChatPage : UserControl
{
    private readonly Shell _shell;
    private readonly BotApi _api;
    private readonly Loader<SettingsData> _loader;
    private readonly Dictionary<string, List<string>> _queues = [];
    private readonly StackPanel _oblasts = new();
    private readonly StackPanel _power = new();
    private ChatOptions _opt = new();
    private Draft _d = new(new());

    public ChatPage(Shell shell, BotApi api)
    {
        (_shell, _api) = (shell, api);
        Content = _loader = new Loader<SettingsData>(api, (a, ct) => a.Settings(ct), Render);
    }

    private UIElement Render(SettingsData data)
    {
        if (!_shell.Settings.CanEdit)
            return Ui.Narrow(Ui.Column(12, Ui.Card(Ui.BotText(data.Settings.Text)),
                Ui.Card(Ui.Column(6, Ui.Text("Этот ПК подключён только для просмотра."),
                    Ui.Text("Чтобы менять настройки отсюда, отправьте боту /app full и имя, под которым ПК подключён (по умолчанию — ПК).")))));
        (_opt, _d) = (data.Options, new Draft(data.Settings));
        Detach(_oblasts);
        Detach(_power);
        ShowOblasts();
        ShowPower();
        var error = new ContentControl { Focusable = false };
        return Ui.Narrow(Ui.Column(12,
            Ui.Card(Ui.Column(8, Ui.Title("🚨 Области и районы"), Ui.Small($"До {Max.Oblasts} областей. Без выбранных районов приходят все тревоги области."), _oblasts)),
            Ui.Card(Ui.Column(8, Ui.Title("💡 Свет и очереди"), Ui.Small($"До {Max.Power} областей, в каждой до {Max.Queues} очередей. Первая — главная: на неё действуют ручные правки."), _power)),
            Ui.Card(Ui.Column(8, Ui.Title("⏰ Напоминания о свете"),
                Ui.Text("До отключения:"), Minutes(_d.Remind, n => _d.Remind = n),
                Ui.Text("До включения:"), Minutes(_d.RemindUp, n => _d.RemindUp = n))),
            Ui.Card(Ui.Column(8, Ui.Title("🌅 Утренняя сводка"), Times(_opt.Summary, _d.Summary, t => _d.Summary = t))),
            Ui.Card(Ui.Column(8, Ui.Title("🌙 Тихие часы"), Ui.Small("Всё без звука, кроме начала тревоги."), Times(_opt.Quiet, _d.Quiet, t => _d.Quiet = t))),
            Ui.Card(Ui.Column(8, Ui.Title("🏷 Типы тревог"), Ui.Small("О выключенном типе не приходит ни начало, ни отбой."),
                Ui.Toggles((_opt.Types ?? []).Select(t => (t.Id, t.Name, !_d.Mute.Contains(t.Id))), (id, on) => { if (on) _d.Mute.Remove(id); else _d.Mute.Add(id); return true; }))),
            error,
            Ui.Buttons(Ui.Button("Сохранить", () => error.Content = Save(), accent: true))));
    }

    private Limits Max => _opt.Max ?? new();

    /// <summary>Панель живёт дольше карточки: при новой отрисовке её надо забрать из прежней.</summary>
    private static void Detach(StackPanel p) => (p.Parent as Panel)?.Children.Remove(p);

    private string OblastName(string id) => _opt.Oblasts?.FirstOrDefault(o => o.Id == id)?.Name ?? id;
    private string SourceName(string src) => _opt.Power?.FirstOrDefault(p => p.Src == src)?.Title ?? src;

    private static UIElement Minutes(int now, Action<int> set, IEnumerable<int> options) =>
        Ui.Chips(options.Append(0).Append(now).Distinct().Order().Select(n => (n, n == 0 ? "Выключено" : $"{n} мин")), now, set);

    private UIElement Minutes(int now, Action<int> set) => Minutes(now, set, _opt.Remind ?? []);

    private static UIElement Times(List<string>? options, string? now, Action<string?> set) =>
        Ui.Chips(new[] { "" }.Concat(options ?? []).Append(now ?? "").Distinct().Select(t => (t, t == "" ? "Выключено" : t.Replace("-", "–"))),
            now ?? "", t => set(t == "" ? null : t));

    // ---------- области и районы ----------

    private void ShowOblasts()
    {
        _oblasts.Children.Clear();
        _oblasts.Children.Add(Ui.Toggles((_opt.Oblasts ?? []).Select(o => (o.Id, o.Name, _d.Oblasts.Contains(o.Id))), (id, on) =>
        {
            if (on && _d.Oblasts.Count >= Max.Oblasts) return false;
            if (on) _d.Oblasts.Add(id); else _d.Oblasts.Remove(id);
            ShowOblasts();
            return true;
        }));
        foreach (var id in _d.Oblasts)
        {
            var sel = string.Join(", ", _d.RaionsOf(id).Select(p => p.Title));
            var text = Ui.Text($"📍 {OblastName(id)}: {(sel == "" ? "вся область" : sel)}");
            text.VerticalAlignment = VerticalAlignment.Center;
            var pick = Ui.Button("Районы…", () => PickRaions(id));
            System.Windows.Automation.AutomationProperties.SetName(pick, "Районы: " + OblastName(id));
            _oblasts.Children.Add(Line(text, pick));
        }
        if (_d.Typed.Count > 0)
            _oblasts.Children.Add(Line(Ui.Small("Ещё действует фильтр, введённый текстом: " + string.Join(", ", _d.Typed)),
                Ui.Button("Убрать", () => { _d.Typed.Clear(); ShowOblasts(); })));
    }

    private static DockPanel Line(UIElement text, Button button)
    {
        var d = new DockPanel { Margin = new Thickness(0, 4, 0, 0) };
        button.Margin = new Thickness(12, 0, 0, 0);
        DockPanel.SetDock(button, Dock.Right);
        d.Children.Add(button);
        d.Children.Add(text);
        return d;
    }

    private void PickRaions(string oblast)
    {
        new RaionPicker(_api, OblastName(oblast), oblast, _d).ShowDialog();
        ShowOblasts();
    }

    // ---------- свет ----------

    private void ShowPower()
    {
        _power.Children.Clear();
        foreach (var (src, chosen) in _d.Power)
        {
            var name = Ui.Text(SourceName(src), bold: true);
            name.VerticalAlignment = VerticalAlignment.Center;
            var remove = Ui.Button("Убрать", () => { _d.Power.RemoveAll(p => p.Src == src); ShowPower(); });
            System.Windows.Automation.AutomationProperties.SetName(remove, "Убрать: " + SourceName(src));
            UIElement list;
            if (_queues.TryGetValue(src, out var all))
                list = Ui.Toggles(chosen.Concat(all).Distinct().OrderBy(Natural, StringComparer.Ordinal).Select(q => (q, q, chosen.Contains(q))), (q, on) =>
                {
                    if (on && chosen.Count >= Max.Queues) return false;
                    if (on) chosen.Add(q); else chosen.Remove(q);
                    return true;
                });
            else
            {
                list = Ui.Small("Загружаю очереди…");
                LoadQueues(src);
            }
            _power.Children.Add(Ui.Column(6, Line(name, remove), list));
        }
        if (_d.Power.Count >= Max.Power) return;
        var free = (_opt.Power ?? []).Where(p => _d.Power.All(x => x.Src != p.Src)).Select(p => (p.Src, p.Title));
        var add = Ui.Pick([("", "➕ Добавить область"), .. free], "", src =>
        {
            if (src == "") return;
            _d.Power.Add((src, []));
            ShowPower();
        });
        System.Windows.Automation.AutomationProperties.SetName(add, "Добавить область света");
        add.Margin = new Thickness(0, 8, 0, 0);
        _power.Children.Add(add);
    }

    /// <summary>«10.1» после «9.2».</summary>
    private static string Natural(string q) => string.Join('.', q.Split('.').Select(p => p.PadLeft(4, '0')));

    private async void LoadQueues(string src)
    {
        List<string> list;
        try { list = (await _api.Queues(src)).Queues ?? []; }
        catch (ApiError e)
        {
            // уже выбранные очереди остаются; список можно запросить снова
            var again = Ui.Column(4, Ui.Error("Очереди не загрузились: " + e.Message), Ui.Button("Повторить", ShowPower));
            var at = _d.Power.FindIndex(p => p.Src == src);
            if (at >= 0 && at < _power.Children.Count && _power.Children[at] is StackPanel { Children.Count: > 1 } box)
            {
                box.Children.RemoveAt(1);
                box.Children.Add(again);
            }
            return;
        }
        _queues[src] = list;
        ShowPower();
    }

    // ---------- сохранение ----------

    /// <summary>Почему сохранять нечего или нельзя; null — вопрос задан.</summary>
    private UIElement? Save()
    {
        if (_d.Unfinished is { } src) return Ui.Error($"Выберите очередь: {SourceName(src)}.");
        var (body, names) = _d.Changes();
        if (body.Count == 0) return Ui.Text("Ничего не изменено.");
        if (AskDialog.Run($"Изменить настройки чата: {string.Join(", ", names)}?\n\nВ чат придёт сообщение об изменении.",
                async () => { await _api.SaveSettings(body); return "Настройки сохранены."; }))
            _loader.Reload();
        return null;
    }
}

/// <summary>Районы и громады одной области: весь район или отдельные громады.</summary>
public class RaionPicker : FormDialog
{
    private readonly string _oblast;
    private readonly Draft _d;
    private readonly ContentControl _list;
    private List<Raion> _raions = [];
    private readonly HashSet<string> _open = [];

    /// <summary>Список загрузился или нет — для снимков экранов.</summary>
    public bool Busy { get; private set; } = true;

    public RaionPicker(BotApi api, string name, string oblast, Draft d) : this(api, name, oblast, d, new ContentControl { Focusable = false }) { }

    private RaionPicker(BotApi api, string name, string oblast, Draft d, ContentControl list) : base(name,
        Ui.Column(10, Ui.Small("Ничего не выбрано — приходят все тревоги области. У громады приходят и тревоги на весь её район."), list))
    {
        (_oblast, _d, _list) = (oblast, d, list);
        _list.Content = Ui.Text("Загружаю районы…");
        Loaded += async (_, _) =>
        {
            try { _raions = (await api.Raions(oblast)).Raions ?? []; Fill(); }
            catch (ApiError e) { _list.Content = Ui.Error(e.Message); }
            finally { Busy = false; }
        };
    }

    private void Fill()
    {
        var sel = _d.RaionsOf(_oblast);
        var col = new StackPanel();
        foreach (var r in _raions)
        {
            var whole = new Place(r.Name);
            var picked = sel.Count(p => p.Raion == r.Name && p.Hromada != "");
            var open = _open.Contains(r.Name);
            var check = Ui.Check(whole.Title + (picked > 0 ? $" (громад: {picked})" : ""), sel.Contains(whole), _ => Toggle(whole));
            check.VerticalAlignment = VerticalAlignment.Center;
            var more = Ui.Button(open ? "Свернуть" : "Громады", () => { if (!_open.Remove(r.Name)) _open.Add(r.Name); Fill(); });
            System.Windows.Automation.AutomationProperties.SetName(more, $"Громады: {r.Name}");
            DockPanel.SetDock(more, Dock.Right);
            col.Children.Add(new DockPanel { Children = { more, check }, Margin = new Thickness(0, 0, 0, 6) });
            if (!open) continue;
            var all = sel.Contains(whole);
            var list = Ui.Toggles((r.Hromadas ?? []).Select(h => (new Place(r.Name, h.Name), h.Title == "" ? h.Name : h.Title, sel.Contains(new Place(r.Name, h.Name)))),
                (p, _) => { Toggle(p); return true; }, enabled: !all);
            list.Margin = new Thickness(28, 0, 0, 8);
            col.Children.Add(list);
        }
        _list.Content = col;
    }

    private void Toggle(Place p)
    {
        _d.Toggle(_oblast, p);
        Fill();
    }
}
