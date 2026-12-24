using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Раздел слева. Live — перечитывается сам: раз в минуту и по новому сообщению бота.</summary>
public record Section(string Id, string Title, bool Live = false);

/// <summary>Экран, внутри которого есть «назад» (Esc).</summary>
public interface IBack
{
    bool Back();
}

/// <summary>Главное окно: слева разделы, справа экран. Закрытие (✕) прячет его в трей.</summary>
public class MainWindow : Window
{
    /// <summary>Разделы этого бота и два общих.</summary>
    public static readonly Section[] Sections =
        [.. Screens.Sections, new("notes", "🔔 Сообщения"), new("settings", "⚙️ Настройки")];

    private static readonly TimeSpan Stale = TimeSpan.FromSeconds(60);

    private readonly Shell _shell;
    private readonly ListBox _nav = new() { BorderThickness = new Thickness(0), Background = null };
    private readonly ContentControl _banner = new() { Focusable = false };
    private readonly ContentControl _update = new() { Focusable = false };
    private readonly ContentControl _title = new() { Focusable = false };
    private readonly ContentControl _page = new() { Focusable = false };
    private readonly TextBlock _state = Ui.Small("");
    private readonly DispatcherTimer _timer;
    private DateTime _readAt;
    private bool _picking;
    private readonly Grid _main = new();
    private readonly ContentControl _lock = new() { Focusable = false, Visibility = Visibility.Collapsed };
    private readonly DispatcherTimer _away = new();
    private long? _leftAt;
    private bool _asking;

    /// <summary>Сколько окно может пробыть в трее или свёрнутым, прежде чем снова спросит Windows Hello.</summary>
    public static TimeSpan LockAfter { get; set; } = TimeSpan.FromMinutes(1);

    public bool Locked { get; private set; }

    public string Section { get; private set; } = Screens.Sections[0].Id;
    public object? Page => _page.Content;

    public MainWindow(Shell shell)
    {
        _shell = shell;
        Title = AppInfo.Title;
        Icon = BitmapFrame.Create(AppInfo.Icon);
        (MinWidth, MinHeight, Width, Height) = (820, 520, 1280, 800);
        WindowStartupLocation = WindowStartupLocation.CenterScreen;
        FontFamily = SystemFonts.MessageFontFamily;
        Place();

        foreach (var (id, title, _) in Sections)
        {
            var item = new ListBoxItem { Content = Ui.Text(title, wrap: false), Tag = id, Padding = new Thickness(12, 9, 12, 9) };
            System.Windows.Automation.AutomationProperties.SetName(item, title);
            _nav.Items.Add(item);
        }
        _nav.SelectionChanged += (_, _) => { if (!_picking && _nav.SelectedItem is ListBoxItem { Tag: string id }) { CloseBanner(); Go(id); } };

        var refresh = Ui.Button("🔄 Обновить", Reload);
        refresh.ToolTip = "F5";
        var head = new DockPanel { Margin = new Thickness(0, 0, 18, 12) };
        DockPanel.SetDock(refresh, Dock.Right);
        head.Children.Add(refresh);
        head.Children.Add(_title);
        _title.VerticalAlignment = VerticalAlignment.Center;

        var right = new DockPanel { Margin = new Thickness(18, 14, 0, 0) };
        foreach (var top in new UIElement[] { _update, _banner, head })
        {
            DockPanel.SetDock(top, Dock.Top);
            right.Children.Add(top);
        }
        right.Children.Add(_page);

        var left = new DockPanel { Margin = new Thickness(8, 12, 0, 12) };
        _state.Margin = new Thickness(12, 0, 4, 0);
        DockPanel.SetDock(_state, Dock.Bottom);
        left.Children.Add(_state);
        left.Children.Add(_nav);

        var g = _main;
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(200) });
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        Grid.SetColumn(right, 1);
        g.Children.Add(left);
        g.Children.Add(right);
        Content = new Grid { Children = { _main, _lock } };

        InputBindings.Add(new KeyBinding(NavigationCommands.Refresh, Key.F5, ModifierKeys.None));
        CommandBindings.Add(new CommandBinding(NavigationCommands.Refresh, (_, _) => Reload()));
        KeyDown += (_, e) => { if (e.Key == Key.Escape) e.Handled = Find<IBack>(_page)?.Back() == true || CloseBanner(); };

        _timer = new DispatcherTimer { Interval = Stale };
        _timer.Tick += (_, _) => { if (IsVisible && WindowState != WindowState.Minimized) Auto(); };
        _timer.Start();
        Activated += (_, _) => { if (DateTime.UtcNow - _readAt > Stale) Auto(); };
        Closing += (_, e) =>
        {
            SavePlace();
            if (_shell.Quitting) return;
            e.Cancel = true;
            Hide();
            _shell.HiddenToTray();
        };
        _away.Tick += (_, _) => Lock();   // закрыть заранее: при показе окна данные не должны мелькнуть
        IsVisibleChanged += (_, _) => Seen();
        StateChanged += (_, _) => Seen();
        Lock();
        ShowState();
        Go(Section);
    }

    // ---------- вход по Windows Hello ----------

    /// <summary>Окно показали или убрали (трей, свёрнуто).</summary>
    private void Seen()
    {
        _away.Stop();
        if (!IsVisible || WindowState == WindowState.Minimized)
        {
            _leftAt ??= Environment.TickCount64;
            _away.Interval = LockAfter;
            _away.Start();
            return;
        }
        if (Environment.TickCount64 - _leftAt >= LockAfter.TotalMilliseconds) Lock();   // ПК спал — таймер мог не успеть
        _leftAt = null;
        Dispatcher.BeginInvoke(Unlock, DispatcherPriority.ApplicationIdle);
    }

    /// <summary>Спрятать экраны, не закрывая их: место в них не теряется. Уведомления приходят и без входа.</summary>
    private void Lock()
    {
        _away.Stop();
        if (Locked || !_shell.Settings.AppLock) return;
        Locked = true;
        foreach (var d in OwnedWindows.Cast<Window>().ToList()) d.Close();   // вопрос об изменении — тоже за замком
        _main.Visibility = Visibility.Collapsed;
        _lock.Visibility = Visibility.Visible;
        ShowLock(null);
    }

    private void ShowLock(string? error)
    {
        var open = Ui.Button("Открыть", Unlock, accent: true);
        open.IsEnabled = !_asking;
        open.HorizontalAlignment = HorizontalAlignment.Center;
        var c = Ui.Column(14, Ui.Title($"🔒 «{AppInfo.Title}»: вход закрыт"), Ui.Text("Подтвердите, что это вы: отпечаток, лицо или PIN Windows."), open,
            error == null ? null : Ui.Error(error));
        c.MaxWidth = 420;
        c.HorizontalAlignment = HorizontalAlignment.Center;
        c.VerticalAlignment = VerticalAlignment.Center;
        _lock.Content = c;
    }

    private async void Unlock()
    {
        if (!Locked || _asking || !IsVisible || WindowState == WindowState.Minimized) return;
        _asking = true;
        ShowLock(null);
        var (no, temporary) = await Hello.State();
        // Hello убрали из Windows: спросить нечем, а настройки — за этим же замком
        var error = no == null ? await Hello.Ask(this, $"Открыть приложение «{AppInfo.Title}»") : temporary ? no + ". Попробуйте ещё раз." : null;
        _asking = false;
        if (error != null)
        {
            ShowLock(error);
            return;
        }
        Locked = false;
        _lock.Visibility = Visibility.Collapsed;
        _lock.Content = null;
        _main.Visibility = Visibility.Visible;
    }

    // ---------- экраны ----------

    /// <param name="arg">Что открыть внутри раздела; понимает Screens.Open.</param>
    public void Go(string section, string arg = "")
    {
        Section = section;
        _picking = true;
        _nav.SelectedItem = _nav.Items.Cast<ListBoxItem>().First(i => (string)i.Tag == section);
        _picking = false;
        _title.Content = Ui.Text(Sections.First(s => s.Id == section).Title, 22, bold: true);
        _readAt = DateTime.UtcNow;
        _page.Content = section == "settings" ? new SettingsPage(_shell)
            : section == "notes" ? new NotesPage(_shell.Notes, _shell.OpenNote)
            : _shell.Api is { } api ? Screens.Open(section, _shell, api, arg) : new SetupPage(_shell);
    }

    public void Reload()
    {
        _readAt = DateTime.UtcNow;
        FindPage(_page)?.Reload();
        _shell.CheckNow();
    }

    /// <summary>Само по себе (раз в минуту, новое сообщение, возврат в окно) перечитывается только то, что меняется часто;
    /// то, что правят или читают, не трогаем.</summary>
    public void Auto()
    {
        _readAt = DateTime.UtcNow;
        if (_page.Content is ILive l) l.Auto();
        else if (Sections.First(s => s.Id == Section).Live) FindPage(_page)?.Reload();
    }

    public static IPage? FindPage(DependencyObject? root) => Find<IPage>(root);

    private static T? Find<T>(DependencyObject? root) where T : class
    {
        if (root is T found) return found;
        if (root == null) return null;
        foreach (var c in LogicalTreeHelper.GetChildren(root).OfType<DependencyObject>())
            if (Find<T>(c) is { } x) return x;
        return null;
    }

    // ---------- сообщения над экраном ----------

    /// <summary>Нажали на уведомление: его текст — сверху, над экраном, куда оно привело.</summary>
    public void ShowNote(Note n)
    {
        var close = Ui.Button("✕", () => CloseBanner());
        close.VerticalAlignment = VerticalAlignment.Top;
        System.Windows.Automation.AutomationProperties.SetName(close, "Закрыть");
        var d = new DockPanel();
        DockPanel.SetDock(close, Dock.Right);
        d.Children.Add(close);
        d.Children.Add(NotesPage.NoteText(n, 10_000));
        var card = Ui.Card(new ScrollViewer { Content = d, MaxHeight = 240, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false },
            n.Category.Alarm ? "SystemFillColorCriticalBackgroundBrush" : "SystemFillColorAttentionBackgroundBrush");
        card.Margin = new Thickness(0, 0, 18, 12);
        _banner.Content = card;
    }

    public bool CloseBanner()
    {
        var was = _banner.Content != null;
        _banner.Content = null;
        return was;
    }

    public void ShowUpdate(string version)
    {
        var row = Ui.Row(12, Ui.Text($"⬆️ Вышла версия {version}"), Ui.Button("Подробнее", () => { _update.Content = null; Go("settings"); }, accent: true),
            Ui.Button("Позже", () => _update.Content = null));
        ((FrameworkElement)row.Children[0]).VerticalAlignment = VerticalAlignment.Center;
        var card = Ui.Card(row);
        card.Margin = new Thickness(0, 0, 18, 12);
        _update.Content = card;
    }

    /// <summary>Строка связи под разделами.</summary>
    public void ShowState()
    {
        _state.Inlines.Clear();
        _state.Inlines.AddRange(Ui.Text(_shell.StateText).Inlines.ToList());
        _state.ToolTip = _shell.Feed?.Error;
    }

    // ---------- место окна ----------

    private void Place()
    {
        if (_shell.Settings.Bounds is not [var x, var y, var w, var h]) return;
        // монитор могли отключить: окно должно попадать на экран хотя бы верхней частью
        var screen = new Rect(SystemParameters.VirtualScreenLeft, SystemParameters.VirtualScreenTop,
            SystemParameters.VirtualScreenWidth, SystemParameters.VirtualScreenHeight);
        if (!screen.Contains(new Point(x + w / 2, y + 20))) return;
        WindowStartupLocation = WindowStartupLocation.Manual;
        (Left, Top, Width, Height) = (x, y, w, h);
        if (_shell.Settings.Maximized) WindowState = WindowState.Maximized;
    }

    private void SavePlace()
    {
        var r = RestoreBounds;
        if (r.IsEmpty) return;
        _shell.Settings.Bounds = [r.X, r.Y, r.Width, r.Height];
        _shell.Settings.Maximized = WindowState == WindowState.Maximized;
        _shell.Settings.Save();
    }
}
