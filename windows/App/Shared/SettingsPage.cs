using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>«Настройки»: подключение, уведомления, автозапуск, обновление, выход.</summary>
public class SettingsPage : UserControl, IPage
{
    private readonly Shell _shell;
    private readonly ContentControl _bot = new() { Focusable = false };
    private readonly ContentControl _notify = new() { Focusable = false };
    private readonly ContentControl _update = new() { Focusable = false };
    private readonly ContentControl _guard = new() { Focusable = false };
    private TextBlock _progress = Ui.Small("");
    private Button? _install;

    public SettingsPage(Shell shell)
    {
        _shell = shell;
        Focusable = false;
        var body = Ui.Column(12, Ui.Card(_bot), Ui.Card(_notify), Ui.Card(_guard), Ui.Card(Start()), Ui.Card(_update), Ui.Card(Exit()));
        body.MaxWidth = 760;
        body.HorizontalAlignment = HorizontalAlignment.Left;
        body.Margin = new Thickness(0, 0, 18, 20);
        Content = new ScrollViewer { Content = body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false };
        Notify();
        Update(shell.Updates.Found != null ? null : "");
        Bot();
        Guard();
        void Progress() => Dispatcher.BeginInvoke(ShowProgress);
        Loaded += (_, _) => { shell.Updates.Changed -= Progress; shell.Updates.Changed += Progress; ShowProgress(); };
        Unloaded += (_, _) => shell.Updates.Changed -= Progress;
    }

    /// <summary>Скачивание идёт и после ухода с экрана: вернулись — оно на виду, и второй раз его не начать.</summary>
    private void ShowProgress()
    {
        if (_install == null) return;
        var p = _shell.Updates.Progress;
        _install.IsEnabled = p == null;
        _progress.Text = p == null ? "Приложение закроется, обновится и откроется снова." : $"Скачиваю: {p}%";
    }

    public void Reload()
    {
        Bot();
        Notify();
    }

    private async void Bot()
    {
        if (_shell.Api is not { } api)
        {
            _bot.Content = Ui.Column(6, Ui.Title("🔌 Подключение"), Ui.Text("ПК не подключён к боту: откройте любой раздел слева."));
            return;
        }
        void Show(params UIElement?[] rest) => _bot.Content = Ui.Column(6, [Ui.Title("🔌 Подключение"), Ui.Text("Адрес: " + api.Url), .. rest]);
        Show(Ui.Small("Проверяю связь…"));
        try
        {
            var me = await api.Me();
            Show(Ui.Text("Устройство: " + me.Device),
                Brand.HasLevels ? Ui.Text("Доступ: " + (me.CanEdit ? "просмотр и изменения" : "только просмотр")) : null,
                Brand.HasLevels && !me.CanEdit ? Ui.Small($"Чтобы менять настройки отсюда, отправьте боту /app full {me.Device}") : null,
                Ui.Text("Версия бота: " + (me.Version is { Length: > 7 } v ? v[..7] : me.Version ?? "неизвестна")));
        }
        catch (ApiError e) { Show(Ui.Error(e.Message)); }
    }

    private async void Guard()
    {
        var s = _shell.Settings;
        var no = await Hello.Unavailable();
        // включить и выключить может только хозяин, иначе проверка ничего не стоит
        CheckBox Switch(string text, bool now, string ask, Action<bool> set)
        {
            CheckBox? box = null;
            box = Ui.Check(text, now, async on =>
            {
                if (no == null && await Hello.Ask(Window.GetWindow(this)!, ask) != null)
                {
                    box!.IsChecked = !on;
                    return;
                }
                set(on);
                s.Save();
            });
            box.IsEnabled = no == null || now;   // без Hello можно только выключить
            return box;
        }
        _guard.Content = Ui.Column(6, Ui.Title("🔒 Защита"),
            no == null ? Ui.Small("Лицо, отпечаток или PIN Windows Hello.") : Ui.Small(no + ". Настроить: Параметры Windows → Учётные записи → Варианты входа."),
            Switch("Спрашивать при открытии приложения", s.AppLock, $"Вход в приложение «{AppInfo.Title}»", on => s.AppLock = on),
            Ui.Small("При запуске и если окно было в трее или свёрнуто дольше минуты. Уведомления приходят и без проверки."),
            Brand.HasLevels ? Switch("Спрашивать перед изменениями в боте", s.Hello ?? no == null, "Проверка перед изменениями", on => s.Hello = on) : null,
            Brand.HasLevels ? Ui.Small("После любой проверки 5 минут не спрашивает.") : null);
    }

    /// <summary>Вид: показывать ли и с каким звуком. Новый звук сразу слышно.</summary>
    private static Grid CatRow(Settings s, Cat c)
    {
        var g = new Grid { MaxWidth = 520, HorizontalAlignment = HorizontalAlignment.Left };
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(300) });
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(180) });
        g.Children.Add(Ui.Check($"{c.Icon} {c.Label}", !s.CatsOff.Contains(c.Id), on =>
        {
            s.CatsOff = on ? [.. s.CatsOff.Where(x => x != c.Id)] : [.. s.CatsOff, c.Id];
            s.Save();
        }));
        var pick = new ComboBox { ItemsSource = ToastXml.Sounds.Select(x => x.Label).ToList(), HorizontalAlignment = HorizontalAlignment.Stretch };
        System.Windows.Automation.AutomationProperties.SetName(pick, "Звук: " + c.Label);
        pick.SelectedIndex = Math.Max(0, Array.FindIndex(ToastXml.Sounds, x => x.Id == s.Sounds.GetValueOrDefault(c.Id, "")));
        pick.SelectionChanged += (_, _) =>
        {
            var id = ToastXml.Sounds[pick.SelectedIndex].Id;
            s.Sounds = new(s.Sounds) { [c.Id] = id };
            s.Save();
            if (id != "none") Test($"Звук для «{c.Label}»", id);
        };
        Grid.SetColumn(pick, 1);
        g.Children.Add(pick);
        return g;
    }

    private void Notify()
    {
        var blocked = Toaster.Blocked();
        var s = _shell.Settings;
        _notify.Content = Ui.Column(8, [Ui.Title("🔔 Уведомления"),
            blocked != null ? Ui.Error("Уведомления " + blocked + ".")
                : Ui.Text(s.Paused ? $"🔕 Пауза до {Fmt.Time(s.PauseUntil!.Value)}" : "✅ Включены: приходят, пока ПК включён и приложение работает в трее"),
            s.Paused ? Ui.Button("Снять паузу", () => { _shell.Pause(null); Notify(); }) : null,
            Ui.Buttons(Ui.Button("🧪 Проверить уведомление", () => Test("Проверка: уведомления доходят")), Ui.Button("🔊 Звук и показ в Windows", () => Ui.Shell("ms-settings:notifications"))),
            Ui.Small("Не видно пробного? Проверьте «Не беспокоить» в Windows (значок колокольчика у часов): тогда уведомления сразу уходят в центр уведомлений."),
            Ui.Check("📌 Важные уведомления не гаснут, пока их не закроют", s.Sticky, on => { s.Sticky = on; s.Save(); }),
            Ui.Small(Brand.AlarmNote),
            Ui.Text("Показывать и с каким звуком:", bold: true),
            .. Brand.Cats.Select(c => CatRow(s, c)),
            Ui.Small("Выключенные виды не показываются, но остаются в разделе «Сообщения». Telegram и телефон от этого не зависят.")]);
    }

    private static void Test(string text, string sound = "")
    {
        try
        {
            Toaster.Show(ToastXml.Summary(text, silent: false, sound), "test");
        }
        catch (Exception e)
        {
            Log.Write("Пробное уведомление: " + e);
            MessageBox.Show("Windows не показала уведомление: " + e.Message, AppInfo.Title, MessageBoxButton.OK, MessageBoxImage.Warning);
        }
    }

    private static StackPanel Start() => Ui.Column(6, Ui.Title("🚀 Запуск"),
        Ui.Check("Запускать вместе с Windows (сразу в трей)", WinSetup.Autostart, on => WinSetup.Autostart = on),
        Ui.Small("Без этого уведомления начнут приходить, только когда вы сами откроете приложение."));

    /// <param name="note">Итог проверки; null — есть новая версия.</param>
    private void Update(string? note)
    {
        var u = _shell.Updates;
        _install = null;
        var items = new List<UIElement?> { Ui.Title("⬆️ Обновление приложения"), Ui.Text("Установлена версия " + AppInfo.Version) };
        if (!u.Installed) items.Add(Ui.Small("Приложение запущено без установки, само оно не обновляется."));
        else if (note == null && u.Found is { } f)
        {
            items.Add(Ui.Text($"Доступна {f.TargetFullRelease.Version} · {Fmt.Bytes(u.DownloadSize)}", bold: true));
            if (!string.IsNullOrWhiteSpace(f.TargetFullRelease.NotesMarkdown)) items.Add(Ui.Text(f.TargetFullRelease.NotesMarkdown.Trim(), 13));
            _progress = Ui.Small("");
            _install = Ui.Button("Скачать и установить", async () =>
            {
                try { await u.Install(_shell.Quit); }
                catch (Exception e)
                {
                    Log.Write("Обновление: " + e);
                    Update("Не удалось обновить: " + e.Message);
                }
            }, accent: true);
            items.Add(_install);
            items.Add(_progress);
            ShowProgress();
        }
        else
        {
            if (!string.IsNullOrEmpty(note)) items.Add(Ui.Text(note));
            items.Add(Ui.Button("🔄 Проверить обновления", async () =>
            {
                Update("Проверяю…");
                try { Update(await u.Check() ? null : "✅ Установлена последняя версия"); }
                catch (Exception e)
                {
                    Log.Write("Проверка обновлений: " + e);
                    Update("Не удалось проверить: " + e.Message);
                }
            }));
        }
        _update.Content = Ui.Column(8, [.. items]);
    }

    private StackPanel Exit() => Ui.Column(8, Ui.Title("🚪 Выход"),
        Ui.Buttons(Ui.Button("Закрыть программу", () =>
            {
                if (Sure("Закрыть приложение? Уведомления на этот ПК не будут приходить, пока вы его не откроете.")) _shell.Quit();
            }),
            _shell.Api == null ? null : Ui.Button("Отключить этот ПК от бота", async () =>
            {
                if (!Sure("Бот отзовёт доступ этого ПК; адрес, токен и история уведомлений будут удалены. Вернуться — новой ссылкой из бота. Отключить?")) return;
                if (!await _shell.Logout())
                    MessageBox.Show("Бот не ответил. Чтобы закрыть доступ этого ПК, отправьте ему /app revoke и имя устройства.",
                        AppInfo.Title, MessageBoxButton.OK, MessageBoxImage.Warning);
            })),
        Ui.Small("Закрытие окна крестиком приложение не останавливает: оно остаётся в трее."));

    private static bool Sure(string text) =>
        MessageBox.Show(text, AppInfo.Title, MessageBoxButton.OKCancel, MessageBoxImage.Question) == MessageBoxResult.OK;
}
