using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using BotApp.Core;
using BotApp.Tests;
using BotApp.Win;

namespace BotApp.Shots;

/// <summary>Shots.exe ПАПКА: открыть каждый экран с выдуманными данными и сохранить снимок. Любая ошибка экрана — код 1.
/// Файл одинаков во всех приложениях ботов; данные и проверки своего — в Own.cs.</summary>
internal static class Harness
{
    public static readonly List<string> Failed = [];
    private static string _dir = "";

    /// <summary>Доступ «с изменениями» или только просмотр — для Own.Answer.</summary>
    public static volatile bool Full = true;

    [STAThread]
    private static int Main(string[] args)
    {
        Velopack.VelopackApp.Build().Run();   // как в самом приложении: без него нет UpdateManager
        _dir = Directory.CreateDirectory(args[0]).FullName;
        var data = Directory.CreateTempSubdirectory("botapp-shots").FullName;
        using var bot = new FakeBot { Answer = Answer, Image = Own.Image };
        var app = new App();
        app.InitializeComponent();
        // цикла app.Run здесь нет, а экраны после await должны возвращаться в поток окна
        SynchronizationContext.SetSynchronizationContext(new DispatcherSynchronizationContext(app.Dispatcher));
        app.DispatcherUnhandledException += (_, e) => { Failed.Add(e.Exception.ToString()); e.Handled = true; };

        var shell = new Shell(app, data);
        shell.Start(showWindow: true);
        shell.Settings.Hello = false;   // на раннере Hello не настроен
        var w = shell.Window!;
        Shot(w, "00-setup");
        w.Go("settings");   // без подключения: обновление и автозапуск должны быть доступны
        Shot(w, "00-settings");
        shell.Use(new Connection(bot.Url, "token_token"), new Me("ПК", Brand.HasLevels ? "full" : null));
        for (var i = 0; i < 3; i++) Wait(w);
        if (shell.Notes.All.Count != Own.Notes.Count) Failed.Add($"Прежние сообщения: {shell.Notes.All.Count} из {Own.Notes.Count}");
        foreach (var dark in new[] { false, true })
        {
            app.ThemeMode = dark ? ThemeMode.Dark : ThemeMode.Light;
            foreach (var s in MainWindow.Sections)
            {
                w.Go(s.Id);
                Shot(w, s.Id + (dark ? "-dark" : ""));
            }
            if (dark) Own.Dark(shell, bot, w);
            else
            {
                Own.Light(shell, bot, w);
                shell.OpenNote(shell.Notes.All[0]);
                Shot(w, "note");
                w.CloseBanner();
                Locks(shell, w);
            }
        }
        app.ThemeMode = ThemeMode.Light;
        if (Brand.HasLevels)
        {
            Full = false;
            shell.CheckNow();   // права поменяли в боте: экран должен заметить сам
            for (var i = 0; i < 3; i++) Wait(w);
            if (shell.Settings.CanEdit) Failed.Add("Приложение не заметило, что изменения запрещены");
            Own.ReadOnly(shell, bot, w);
        }
        KeepsPlace(shell, w);
        if (shell.Feed!.State != FeedState.Ok) Failed.Add("Опрос бота: " + shell.Feed.State + " " + shell.Feed.Error);
        shell.Quit();
        foreach (var f in Failed) Console.WriteLine("FAIL " + f);
        Console.WriteLine($"Снимков: {Directory.GetFiles(_dir, "*.png").Length}, ошибок: {Failed.Count}");
        return Failed.Count == 0 ? 0 : 1;
    }

    private static (int, string) Answer(string request)
    {
        var path = request.Split(' ')[1].Split('?')[0];
        object? body;
        if (path == "/me") body = new Me("ПК", Brand.HasLevels ? Full ? "full" : "read" : null, "0123456789abcdef");
        else if (path == "/events")
        {
            var after = request.Contains("after=") ? long.Parse(request.Split("after=")[1].Split('&')[0]) : (long?)null;
            if (request.Contains("wait=")) Thread.Sleep(1500);
            body = new EventsResp(after == null ? [] : Own.Notes.Where(e => e.Id > after).ToList(), Own.Notes.Count);
        }
        else
            try { body = Own.Answer(request, path); }
            catch (Exception e) { body = null; Failed.Add($"{request}: {e.Message}"); }
        return body switch
        {
            null => (404, """{"error":"not_found"}"""),
            string s => (200, s),
            _ => (200, System.Text.Encoding.UTF8.GetString(Json.Write(body))),
        };
    }

    /// <summary>Вход по Windows Hello: закрывается после трея, отказ не открывает, место на экране не теряется.</summary>
    private static void Locks(Shell shell, MainWindow w)
    {
        var (state, request, after) = (Hello.State, Hello.Request, MainWindow.LockAfter);
        string? answer = "Windows Hello не подтвердил, что это вы.";
        var asked = 0;
        Hello.State = () => Task.FromResult<(string?, bool)>((null, false));
        Hello.Request = (_, _) => { asked++; return Task.FromResult<string?>(answer); };
        var main = (UIElement)((Panel)w.Content).Children[0];
        void Expect(bool locked, int times, string when)
        {
            if (w.Locked != locked || main.IsVisible == locked || asked != times) Failed.Add($"Замок, {when}: закрыт {w.Locked}, экран виден {main.IsVisible}, вопросов {asked}");
        }
        shell.Settings.AppLock = true;
        w.Go("settings");
        Wait(w);
        Find<ScrollViewer>((DependencyObject)w.Page!)!.ScrollToEnd();
        Shot(w, "settings-guard");
        w.Hide();
        Wait(w);
        shell.ShowWindow();
        Wait(w);
        Expect(false, 0, "вернулись сразу");
        MainWindow.LockAfter = TimeSpan.FromMilliseconds(300);
        w.Hide();
        Wait(w);
        if (!w.Locked) Failed.Add("Замок: окно в трее не закрылось");
        shell.ShowWindow();
        Shot(w, "locked");
        Expect(true, 1, "отказ");
        shell.OpenNote(shell.Notes.All[1]);
        Wait(w);
        Expect(true, 1, "уведомление при закрытом окне");
        w.Go("settings");
        var page = w.Page;
        answer = null;
        Click(w, "Открыть");
        Wait(w);
        Expect(false, 2, "подтвердили");
        if (w.Page != page) Failed.Add("Замок: экран открыт заново");
        w.CloseBanner();
        w.WindowState = WindowState.Minimized;
        Wait(w);
        var closed = w.Locked;
        Hello.State = () => Task.FromResult<(string?, bool)>(("занят", true));
        w.WindowState = WindowState.Normal;
        Wait(w);
        if (!closed) Failed.Add("Замок: свёрнутое окно не закрылось");
        Expect(true, 2, "Hello занят");
        Hello.State = () => Task.FromResult<(string?, bool)>(("не настроен", false));
        Click(w, "Открыть");
        Wait(w);
        Expect(false, 2, "Hello убрали из Windows");
        shell.Settings.AppLock = false;
        (Hello.State, Hello.Request, MainWindow.LockAfter) = (state, request, after);
    }

    /// <summary>История: новые внизу и видны сразу; новое сообщение не сбивает место, если читают старые.</summary>
    private static void KeepsPlace(Shell shell, MainWindow w)
    {
        var now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        var cat = Brand.Cats[0].Id;
        shell.Notes.Add(Enumerable.Range(1000, 60).Select(i => new Note(i, now - i, cat, "Сообщение " + i)));
        w.Go("notes");
        Wait(w);
        var scroll = Find<ScrollViewer>((DependencyObject)w.Page!)!;
        bool AtEnd() => scroll.ScrollableHeight > 0 && Math.Abs(scroll.VerticalOffset - scroll.ScrollableHeight) <= 1;
        ButtonBase Card(string name) => Button(scroll, name)!;
        double Top(string name) => Card(name).TranslatePoint(default, scroll).Y;
        if (!AtEnd()) Failed.Add($"История открылась не на новых: {scroll.VerticalOffset} из {scroll.ScrollableHeight}");
        if (All<ButtonBase>(scroll).Last() != Card(shell.Notes.All[0].Head)) Failed.Add("Последнее сообщение истории — не внизу");
        Shot(w, "notes-long");
        scroll.ScrollToVerticalOffset(700);
        Wait(w);
        var was = scroll.Content;
        w.Auto();
        if (scroll.Content != was) Failed.Add("История перерисована, хотя нового нет");
        shell.Notes.Add([new(2000, now + 1, cat, "Самое новое")]);
        w.Auto();
        Wait(w);
        if (scroll.Content == was || Math.Abs(scroll.VerticalOffset - 700) > 1) Failed.Add($"Прокрутка истории сбилась: {scroll.VerticalOffset}");
        scroll.ScrollToEnd();
        Wait(w);
        shell.Notes.Add([new(2001, now + 2, cat, "Ещё новее")]);
        w.Auto();
        Wait(w);
        if (!AtEnd() || Top("Ещё новее") > scroll.ViewportHeight) Failed.Add("Читали последние, а новое сообщение не показалось");
        // история полна: новое вытесняет самое старое сверху
        shell.Notes.Add(Enumerable.Range(3000, 300).Select(i => new Note(i, now + i, cat, "Сообщение " + i)));
        w.Auto();
        Wait(w);
        scroll.ScrollToVerticalOffset(5000);
        Wait(w);
        var (name, top) = ("Сообщение 3100", Top("Сообщение 3100"));
        shell.Notes.Add(Enumerable.Range(4000, 5).Select(i => new Note(i, now + i, cat, "Сообщение " + i)));
        w.Auto();
        Wait(w);
        if (Math.Abs(Top(name) - top) > 1) Failed.Add($"Полная история сдвинулась: {top} → {Top(name)}");
    }

    // ---------- руки и глаза ----------

    public static IEnumerable<T> All<T>(DependencyObject root) where T : class =>
        (root is T t ? new[] { t } : []).Concat(LogicalTreeHelper.GetChildren(root).OfType<DependencyObject>().SelectMany(All<T>));

    public static T? Find<T>(DependencyObject root) where T : class => All<T>(root).FirstOrDefault();

    public static ButtonBase? Button(DependencyObject root, string name) =>
        All<ButtonBase>(root).FirstOrDefault(b => System.Windows.Automation.AutomationProperties.GetName(b) == name || b.Content is TextBlock t && TextOf(t) == name);

    public static string TextOf(TextBlock t) => new System.Windows.Documents.TextRange(t.ContentStart, t.ContentEnd).Text;

    public static bool Shows(DependencyObject root, string text) => All<TextBlock>(root).Any(t => TextOf(t).Contains(text));

    public static void Click(DependencyObject root, string name)
    {
        if (Button(root, name) is not { } b) { Failed.Add("Нет кнопки: " + name); return; }
        if (!b.IsEnabled) { Failed.Add("Кнопка недоступна: " + name); return; }
        if (b is ToggleButton t) t.IsChecked = t is RadioButton || t.IsChecked != true;
        b.RaiseEvent(new RoutedEventArgs(ButtonBase.ClickEvent));
    }

    /// <summary>Нажать кнопку, которая открывает окно, и пройти его: само окно держит поток, поэтому шаги ставим заранее.</summary>
    public static void Modal(DependencyObject root, string button, params Action<Window>[] steps)
    {
        var done = 0;
        Window? last = null;
        async void Next()
        {
            foreach (var step in steps)
            {
                await Task.Delay(700);
                last = Application.Current.Windows.OfType<Window>().LastOrDefault(x => x is AskDialog or FormDialog && x.IsVisible);
                if (last == null) { Failed.Add($"«{button}»: окно не открылось (шаг {done + 1})"); return; }
                step(last);
                done++;
            }
            await Task.Delay(500);
            foreach (var x in Application.Current.Windows.OfType<Window>().Where(x => x is AskDialog or FormDialog).ToList()) x.Close();   // не зависнуть
        }
        Application.Current.Dispatcher.BeginInvoke(Next);
        Click(root, button);
        Wait(Application.Current.Windows.OfType<MainWindow>().First());
        if (done != steps.Length) Failed.Add($"«{button}»: пройдено шагов {done} из {steps.Length}");
    }

    /// <summary>Вопрос AskDialog: снимок, «Да» и закрыть итог.</summary>
    public static Action<Window>[] Yes(string? shot = null, string yes = "Да", bool danger = false) =>
    [
        d => { if (shot != null) Shot(d, shot, wait: false); Click(d, yes); },
        .. danger ? [d => { }, d => Click(d, "Точно, да")] : Array.Empty<Action<Window>>(),
        d => { if (shot != null) Shot(d, shot + "-done", wait: false); d.Close(); },
    ];

    public static void Sent(FakeBot bot, string request)
    {
        lock (bot.Requests) if (!bot.Requests.Contains(request)) Failed.Add("До бота не дошло: " + request);
    }

    /// <summary>Дать экрану загрузиться и нарисоваться.</summary>
    public static void Wait(Window w)
    {
        var frame = new DispatcherFrame();
        var t = new DispatcherTimer(TimeSpan.FromMilliseconds(900), DispatcherPriority.ApplicationIdle, (_, _) => frame.Continue = false, w.Dispatcher);
        Dispatcher.PushFrame(frame);
        t.Stop();
    }

    /// <summary>Весь экран раздела, даже если он длиннее монитора: рисуется то, что внутри прокрутки.</summary>
    public static void ShotTall(MainWindow w, string name)
    {
        Wait(w);
        if (All<ScrollViewer>((DependencyObject)w.Page!).Select(s => s.Content as FrameworkElement).MaxBy(c => c?.ActualHeight ?? 0) is { } page) Save(page, w, name, page.ActualWidth, page.ActualHeight);
        else Failed.Add("Нечего снимать: " + name);
    }

    public static void Shot(Window w, string name, bool wait = true)
    {
        if (wait) Wait(w);
        w.UpdateLayout();   // только что добавленное ещё не разложено
        Save((FrameworkElement)w.Content, w, name, w.ActualWidth, w.ActualHeight);
    }

    private static void Save(FrameworkElement root, Window w, string name, double width, double height)
    {
        var bmp = new RenderTargetBitmap((int)width, (int)height, 96, 96, PixelFormats.Pbgra32);
        var v = new DrawingVisual();
        using (var c = v.RenderOpen())
        {
            var all = new Rect(0, 0, width, height);
            c.DrawRectangle(w.Background is SolidColorBrush { Color.A: 255 } b ? b : new SolidColorBrush(name.EndsWith("-dark") ? Color.FromRgb(32, 32, 32) : Color.FromRgb(243, 243, 243)), null, all);
            c.DrawRectangle(new VisualBrush(root) { Stretch = Stretch.None, AlignmentX = AlignmentX.Left, AlignmentY = AlignmentY.Top }, null, new Rect(root == w.Content ? root.Margin.Left : 0, root == w.Content ? root.Margin.Top : 0, root.ActualWidth, root.ActualHeight));
        }
        bmp.Render(v);
        var enc = new PngBitmapEncoder();
        enc.Frames.Add(BitmapFrame.Create(bmp));
        using var f = File.Create(Path.Combine(_dir, name + ".png"));
        enc.Save(f);
    }
}
