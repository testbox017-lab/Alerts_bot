using System.IO;
using System.Net.NetworkInformation;
using System.Windows;
using Microsoft.Win32;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Приложение целиком: подключение, опрос бота, трей, окно. Живёт, пока не выбран «Выход».</summary>
public class Shell
{
    private readonly App _app;
    private readonly string _dir;
    private readonly string _offlineDir;
    private Tray? _tray;
    private CancellationTokenSource? _feedStop;
    private DateTime _checkedAt;
    private string? _alarm;

    public Settings Settings { get; }
    public NoteStore Notes { get; }
    public Updates Updates { get; } = new();
    public BotApi? Api { get; private set; }
    public Feed? Feed { get; private set; }
    public MainWindow? Window { get; private set; }
    public bool Quitting { get; private set; }

    /// <summary>Почему показан экран подключения (токен отозван), или null.</summary>
    public string? SetupNotice { get; private set; }

    public Shell(App app, string dir)
    {
        (_app, _dir, _offlineDir) = (app, dir, Path.Combine(dir, "offline"));
        Settings = Settings.Load(dir);
        Notes = new NoteStore(Path.Combine(dir, "notes.json"));
    }

    public void Start(bool showWindow)
    {
        try { WinSetup.Register(); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or System.Security.SecurityException) { Log.Write("Реестр: " + e.Message); }
        AskDialog.Guard = w => Hello.Check(w, Settings);
        _tray = new Tray(this);
        Connect();
        if (Api == null && Settings.Url != null)
            SetupNotice = "Сохранённый токен не читается (другой пользователь Windows или перенос на другой ПК). Подключите ПК заново.";
        if (showWindow) ShowWindow();
        SystemEvents.PowerModeChanged += (_, e) => { if (e.Mode == PowerModes.Resume) Feed?.Wake(); };
        NetworkChange.NetworkAvailabilityChanged += (_, e) => { if (e.IsAvailable) Feed?.Wake(); };
        _ = DailyUpdateCheck();
    }

    // ---------- подключение ----------

    public void Connect()
    {
        _feedStop?.Cancel();
        (Api, Feed) = (null, null);
        if (Settings.Connection() is not { } c) return;
        Api = new BotApi(c, new Offline(_offlineDir, c.Token), onDenied: () => UiThread(() => Denied(c)));
        var stop = _feedStop = new CancellationTokenSource();
        Feed = new Feed(Api, () => Settings.LastEvent, v =>
        {
            if (stop.IsCancellationRequested) return;   // ответ прежнему подключению: номер уже не наш
            Settings.LastEvent = v;
            Settings.Save();
        }, batch =>
        {
            if (stop.IsCancellationRequested) return;
            var fresh = Notes.Add(batch.Notes);
            UiThread(() => Arrived(fresh, batch.History));
        }, Brand.LongPoll);
        var feed = Feed;
        feed.Changed += () => UiThread(() => { if (Feed == feed) FeedChanged(); });
        _ = Task.Run(async () =>
        {
            while (!stop.IsCancellationRequested)
            {
                try { await feed.Run(stop.Token); return; }
                catch (OperationCanceledException) { return; }
                catch (Exception e) { Log.Write("Опрос бота: " + e); }   // неожиданная ошибка не должна оставить без уведомлений
                await Task.Delay(Feed.Every);
            }
        });
    }

    /// <summary>Подключили ссылкой из бота.</summary>
    public void Use(Connection c, Me me)
    {
        Offline.Wipe(_offlineDir);
        Settings.SetConnection(c);
        Settings.CanEdit = me.CanEdit;
        Settings.Save();
        SetupNotice = null;
        _checkedAt = default;
        Connect();
        Window?.Go(Screens.Sections[0].Id);
        FeedChanged();
    }

    private void Denied(Connection c)
    {
        if (Api == null || Settings.Connection() != c) return;
        // История и настройки остаются: нужна только новая ссылка
        SetupNotice = "Бот не принимает токен этого ПК: доступ отозван или устройство с этим именем подключили заново. " +
                      "Подключите ПК новой ссылкой — история и настройки сохранятся.";
        Forget();
        Balloon("Нет доступа к боту", $"Токен отозван: откройте приложение «{AppInfo.Title}» и подключите ПК заново.");
    }

    /// <summary>Отключить ПК: бот отзывает токен, на диске не остаётся ни токена, ни данных. false — бот не ответил.</summary>
    public async Task<bool> Logout()
    {
        var revoked = false;
        _feedStop?.Cancel();
        Api = null;   // запрос, который получит отказ уже после отзыва токена, — не «доступ отозван» (см. Denied)
        if (Settings.Connection() is { } c)
        {
            try { await new BotApi(c).Logout(); revoked = true; }
            catch (ApiError e) { revoked = e.Denied; }   // уже отозван — закрывать нечего
        }
        SetupNotice = null;
        Forget();
        Notes.Clear();
        try { Toaster.Clear(); } catch (Exception e) { Log.Write("Уведомления не убраны: " + e.Message); }
        return revoked;
    }

    private void Forget()
    {
        _feedStop?.Cancel();
        (Api, Feed, _alarm) = (null, null, null);
        Settings.SetConnection(null);
        Offline.Wipe(_offlineDir);
        Window?.Go(Screens.Sections[0].Id);
        FeedChanged();
    }

    // ---------- новое от бота ----------

    /// <param name="history">Прежние сообщения при первом подключении: без уведомлений.</param>
    private void Arrived(List<Note> notes, bool history)
    {
        if (notes.Count == 0) return;
        if (!history) Notify(notes);
        _checkedAt = default;
        if (Window is { IsVisible: true }) Window.Auto();
    }

    private void Notify(List<Note> notes)
    {
        try { Toaster.Show(ToastPlan.For(notes, Settings.CatsOff, Settings.Paused), Settings.Look); }
        catch (Exception e)
        {
            Log.Write("Уведомление Windows не показано: " + e.Message);
            var n = notes[^1];
            if (!Settings.Paused && !Settings.CatsOff.Contains(n.Cat)) Balloon(n.Head, n.Text);
        }
    }

    private async void FeedChanged()
    {
        Window?.ShowState();
        _tray?.Update(_alarm, Feed?.State);
        if (Feed?.State != FeedState.Ok || Api is not { } api || DateTime.UtcNow - _checkedAt < TimeSpan.FromMinutes(5)) return;
        _checkedAt = DateTime.UtcNow;
        try
        {
            var alarm = await Screens.Alarm(api);
            var me = await api.Me();
            if (Api != api) return;
            _alarm = alarm;
            _tray?.Update(_alarm, Feed?.State);
            if (me.CanEdit == Settings.CanEdit) return;
            Settings.CanEdit = me.CanEdit;   // права поменяли в боте: кнопки изменений появились или пропали
            Settings.Save();
            Window?.Go(Window.Section);
        }
        catch (ApiError) { _checkedAt = default; }
    }

    public string StateText => Feed == null ? "Не подключено" : Feed.State switch
    {
        FeedState.Starting => "Подключаюсь…",
        FeedState.Ok => "🟢 На связи",
        FeedState.OldBot => "🟡 Обновите бота: он ещё не умеет присылать уведомления на ПК",
        FeedState.Denied => "🔴 Нет доступа",
        _ => "🔴 Нет связи" + (Feed.OkAt is { } t ? " с " + Fmt.Time(t) : ""),
    } + (Settings.Paused ? $"\n🔕 Пауза до {Fmt.Time(Settings.PauseUntil!.Value)}" : "");

    public void CheckNow()
    {
        _checkedAt = default;
        Feed?.Wake();
    }

    public void Pause(DateTimeOffset? until)
    {
        Settings.PauseUntil = until;
        Settings.Save();
        FeedChanged();
    }

    private void Balloon(string title, string text) => _tray?.Balloon(title, text);

    // ---------- окно ----------

    public void ShowWindow()
    {
        if (Window == null)
        {
            Window = new MainWindow(this);
            OfferUpdate();   // нашли, пока окна ещё не было (запуск вместе с Windows)
        }
        Window.Show();
        if (Window.WindowState == WindowState.Minimized) SystemCommands.RestoreWindow(Window);   // развёрнутое — снова развёрнутым
        Window.Activate();
    }

    public void HiddenToTray()
    {
        if (Settings.TrayHintShown) return;
        Settings.TrayHintShown = true;
        Settings.Save();
        Balloon($"«{AppInfo.Title}»: приложение работает в трее", "Уведомления будут приходить дальше. Выйти совсем: правой кнопкой по значку → «Выход».");
    }

    /// <summary>Нажатие на уведомление: ссылка приложения из командной строки. Чужие ссылки не понимаем.</summary>
    public void Open(string[] args)
    {
        if (args.Select(ToastXml.ParseOpen).FirstOrDefault(x => x != null) is not { } link) return;
        ShowWindow();
        if (Api == null) return;
        if (link.Id is { } id && Notes.Find(id) is { } note) OpenNote(note);
        else Window!.Go("notes");
    }

    /// <summary>Перейти туда, куда ведёт сообщение бота.</summary>
    public void OpenNote(Note n)
    {
        ShowWindow();
        var (section, arg) = Screens.For(n);
        if (section == "notes" && Window!.Page is NotesPage) Window.Auto();   // уже там — место в списке не терять
        else Window!.Go(section, arg);
        Window!.ShowNote(n);
    }

    private async Task DailyUpdateCheck()
    {
        while (!Quitting)
        {
            var next = TimeSpan.FromHours(24);
            try { if (Updates.Progress == null && await Updates.Check()) OfferUpdate(); }
            catch (Exception e)
            {
                Log.Write("Проверка обновлений: " + e.Message);
                next = TimeSpan.FromMinutes(30);   // сразу после входа в Windows сети ещё может не быть
            }
            await Task.Delay(next);
        }
    }

    private void OfferUpdate()
    {
        if (Updates.Found is { } f) Window?.ShowUpdate(f.TargetFullRelease.Version.ToString());
    }

    public void Quit()
    {
        if (Quitting) return;
        Quitting = true;
        _feedStop?.Cancel();
        Window?.Close();
        _tray?.Dispose();   // иначе значок остаётся в трее, пока по нему не проведут мышью
        _app.Shutdown();
    }

    private void UiThread(Action a) => _app.Dispatcher.BeginInvoke(a);
}
