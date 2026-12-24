using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Графики света: каждая очередь — карточкой со шкалой суток, ниже — текст бота.</summary>
public class PowerPage : UserControl
{
    private readonly Loader<PowerResp> _loader;
    private readonly Shell _shell;
    private readonly BotApi _api;
    private readonly List<Action> _ticks = [];

    /// <summary>Который час: в снимках экранов — постоянное время.</summary>
    public static Func<DateTimeOffset> Clock { get; set; } = () => DateTimeOffset.Now;

    public PowerPage(Shell shell, BotApi api)
    {
        (_shell, _api) = (shell, api);
        Content = _loader = new Loader<PowerResp>(api, (a, ct) => a.Power(ct), Render) { Same = Tick };
    }

    private void Tick()
    {
        foreach (var t in _ticks) t();
    }

    private UIElement Render(PowerResp r)
    {
        _ticks.Clear();
        var queues = r.Queues ?? [];
        var main = queues.FirstOrDefault(q => q.Main && !q.Reference);
        return Ui.Narrow(Ui.Column(12, [.. queues.Select(Queue),
            r.Edit && main != null ? Ui.Buttons(Ui.Button("✏️ Исправить график", () => Edit(queues))) : null,
            Ui.Card(Ui.BotText(r.Text))]));
    }

    private UIElement Queue(QueueDto q)
    {
        var state = Ui.Text("", 15);
        void Now() => Ui.Set(state, Schedule.Text(q, Clock()));
        _ticks.Add(Now);
        Now();
        var today = Schedule.DayOf(Clock());
        var title = $"{q.Oblast ?? q.Name} · {q.Queue}";
        var days = Schedule.Days(q).Where(d => d.Key >= today).Select(d => (UIElement?)Ui.Column(4,
            Ui.Text($"{(d.Key == today ? "Сегодня" : d.Key == today.AddDays(1) ? "Завтра" : d.Key.ToString("dd.MM"))}: {Schedule.DayText(d.Value)}"
                + ((q.Manual ?? []).Contains(Schedule.Iso(d.Key)) ? " ✏️ исправлено вручную" : ""), 13),
            Bar(d.Value, d.Key == today)));
        return Ui.Card(Ui.Column(10, [Ui.Title(title), state, .. days]));
    }

    /// <summary>Сутки полосой: красное — без света, черта — сейчас.</summary>
    private Grid Bar(List<Cut> cuts, bool today)
    {
        var bar = new Grid { Height = 18, ClipToBounds = true };
        void Part(int minutes, string brush)
        {
            if (minutes <= 0) return;
            bar.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(minutes, GridUnitType.Star) });
            var b = new Border();
            b.SetResourceReference(Border.BackgroundProperty, brush);
            Grid.SetColumn(b, bar.ColumnDefinitions.Count - 1);
            bar.Children.Add(b);
        }
        var at = 0;
        foreach (var c in Schedule.Merged(cuts))
        {
            Part(c.From - at, "SystemFillColorSuccessBrush");
            Part(c.To - c.From, "SystemFillColorCriticalBrush");
            at = c.To;
        }
        Part(1440 - at, "SystemFillColorSuccessBrush");

        var g = new Grid { Children = { bar } };
        g.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        g.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        if (today)
        {
            var before = new ColumnDefinition();
            var after = new ColumnDefinition();
            var mark = new Border { Width = 3, HorizontalAlignment = HorizontalAlignment.Left };
            mark.SetResourceReference(Border.BackgroundProperty, "TextFillColorPrimaryBrush");
            Grid.SetColumn(mark, 1);
            var over = new Grid { Children = { mark }, Margin = new Thickness(0, -3, 0, -3) };
            over.ColumnDefinitions.Add(before);
            over.ColumnDefinitions.Add(after);
            void Move()
            {
                var m = Schedule.InKyiv(Clock()).TimeOfDay.TotalMinutes;
                (before.Width, after.Width) = (new GridLength(m, GridUnitType.Star), new GridLength(1440 - m, GridUnitType.Star));
            }
            Move();
            _ticks.Add(Move);
            g.Children.Add(over);
        }
        var hours = new Grid { Margin = new Thickness(0, 4, 0, 0) };
        for (var i = 0; i < 4; i++) hours.ColumnDefinitions.Add(new ColumnDefinition());
        for (var i = 0; i <= 4; i++)
        {
            var t = Ui.Small((i * 6).ToString());
            t.HorizontalAlignment = i == 4 ? HorizontalAlignment.Right : HorizontalAlignment.Left;
            Grid.SetColumn(t, Math.Min(i, 3));
            hours.Children.Add(t);
        }
        Grid.SetRow(hours, 1);
        g.Children.Add(hours);
        return g;
    }

    // ---------- ручная правка ----------

    private void Edit(List<QueueDto> queues)
    {
        var e = new SvetEditor(queues, Schedule.DayOf(Clock()));
        if (!e.Ask()) return;
        var day = e.Day.ToString("dd.MM");
        var cuts = e.Cuts;
        var question = cuts == null ? $"Убрать ручную правку графика на {day}? Снова будет график облэнерго."
            : $"Поставить график на {day}: {Schedule.DayText(cuts)}? По нему бот будет напоминать всем в этом чате.";
        if (AskDialog.Run(question, async () => { await _api.SaveSvet(e.Day, cuts); return "График сохранён."; })) _loader.Reload();
    }
}

/// <summary>Отрезки без света на сегодня или завтра. Правка действует на очереди главной области, как /svet в боте.</summary>
public class SvetEditor
{
    private readonly FormDialog _form;
    private readonly ContentControl _rows = new() { Focusable = false };
    private readonly ContentControl _error = new() { Focusable = false };
    private readonly SortedDictionary<DateOnly, List<Cut>> _days;
    private readonly HashSet<string> _manual;
    private List<Cut> _cuts = [];

    public DateOnly Day { get; private set; }

    /// <summary>Что поставить; null — убрать ручную правку.</summary>
    public List<Cut>? Cuts { get; private set; }

    public Window Window => _form;

    public SvetEditor(List<QueueDto> queues, DateOnly today)
    {
        var mains = queues.Where(q => q.Main && !q.Reference).ToList();
        _days = Schedule.Days(mains[0]);
        _manual = [.. mains.SelectMany(q => q.Manual ?? [])];
        var note = mains.Count > 1 ? $"Правка общая для всех ваших очередей в этой области ({string.Join(", ", mains.Select(q => q.Queue))})."
            : $"Очередь {mains[0].Queue}, {mains[0].Oblast ?? mains[0].Name}.";
        _form = new FormDialog("Исправить график", Ui.Column(12,
            Ui.Chips([(today, "Сегодня"), (today.AddDays(1), "Завтра")], today, Pick), Ui.Small(note), _rows, _error), "Дальше", Check);
        Pick(today);
    }

    public bool Ask() => _form.Ask();

    private void Pick(DateOnly day)
    {
        Day = day;
        _cuts = [.. _days.GetValueOrDefault(day) ?? []];
        Show();
    }

    private void Show()
    {
        _error.Content = null;
        var times = Enumerable.Range(0, 49).Select(i => i * 30).Concat(_cuts.SelectMany(c => new[] { c.From, c.To })).Distinct().Order()
            .Select(m => (m, Schedule.Hhmm(m))).ToList();
        var rows = _cuts.Select((c, i) =>
        {
            var remove = Ui.Button("✕", () => { _cuts.RemoveAt(i); Show(); });
            System.Windows.Automation.AutomationProperties.SetName(remove, "Убрать отрезок");
            var dash = Ui.Text("–");
            dash.VerticalAlignment = VerticalAlignment.Center;
            return (UIElement?)Ui.Row(8, Ui.Pick(times, c.From, m => _cuts[i] = _cuts[i] with { From = m }), dash,
                Ui.Pick(times, c.To, m => _cuts[i] = _cuts[i] with { To = m }), remove);
        });
        _rows.Content = Ui.Column(8, [_cuts.Count == 0 ? Ui.Text("Без отключений весь день.") : Ui.Text("Когда света нет:"), .. rows,
            Ui.Buttons(Ui.Button("➕ Добавить отрезок", () => { _cuts.Add(Schedule.Next(_cuts)); Show(); }),
                _manual.Contains(Schedule.Iso(Day)) ? Ui.Button("↩️ Вернуть график облэнерго", Drop) : null)]);
    }

    private void Drop()
    {
        Cuts = null;
        _form.DialogResult = true;
    }

    private bool Check()
    {
        if (_cuts.Any(c => !c.Ok))
        {
            _error.Content = Ui.Error("Конец отрезка должен быть позже начала. Через полночь — двумя отрезками: до 24:00 сегодня и с 00:00 завтра.");
            return false;
        }
        Cuts = Schedule.Merged(_cuts);
        return true;
    }
}
