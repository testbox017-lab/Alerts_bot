using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Text;
using BotApp.Core;
using Velopack;

namespace BotApp.Win;

public static class Program
{
    private const string InstanceName = Brand.DataName;
    private static Mutex? _mutex;

    [DllImport("user32.dll")]
    private static extern bool AllowSetForegroundWindow(int pid);

    [STAThread]
    public static int Main(string[] args)
    {
        // Первым делом: установка, обновление и удаление запускают нас со своими ключами и ждут быстрого ответа
        VelopackApp.Build()
            .OnBeforeUninstallFastCallback(_ => WinSetup.RemoveAll())
            .Run();
        BotApi.Version = AppInfo.Version;
        if (args is ["--selftest", var report]) return SelfTest.Run(report);
        if (args is ["--selfupdate", var updateReport]) return SelfTest.Update(updateReport);

        _mutex = new Mutex(true, @"Local\" + InstanceName, out var first);
        if (!first) return PassToFirst(args);

        AppDomain.CurrentDomain.UnhandledException += (_, e) => Log.Write("Сбой: " + e.ExceptionObject);
        TaskScheduler.UnobservedTaskException += (_, e) => { Log.Write("Сбой в фоне: " + e.Exception); e.SetObserved(); };
        var app = new App();
        app.InitializeComponent();
        app.DispatcherUnhandledException += (_, e) =>
        {
            Log.Write("Сбой окна: " + e.Exception);
            e.Handled = true;   // приложение в трее важнее одного экрана: уведомления должны приходить дальше
        };
        var shell = new Shell(app, AppInfo.DataDir);
        app.Startup += (_, _) =>
        {
            shell.Start(showWindow: !args.Contains("--tray"));
            shell.Open(args);
            _ = Listen(shell);
        };
        // Выключение ПК: окно не должно прятаться в трей вместо закрытия
        app.SessionEnding += (_, _) => shell.Quit();
        app.Run();
        GC.KeepAlive(_mutex);
        return 0;
    }

    /// <summary>Второй запуск: передать ссылку уже работающему приложению (или попросить показать окно) и выйти.</summary>
    private static int PassToFirst(string[] args)
    {
        if (args.Contains("--tray")) return 0;
        try
        {
            using var pipe = new NamedPipeClientStream(".", InstanceName, PipeDirection.Out, PipeOptions.CurrentUserOnly);
            pipe.Connect(5000);
            AllowSetForegroundWindow(-1);   // иначе Windows не даст первому процессу вывести окно вперёд
            pipe.Write(Encoding.UTF8.GetBytes(args.FirstOrDefault(a => ToastXml.ParseOpen(a) != null) ?? "show"));
        }
        catch (Exception e) when (e is IOException or TimeoutException or UnauthorizedAccessException)
        {
            Log.Write("Не удалось связаться с открытым приложением: " + e.Message);
            return 1;
        }
        return 0;
    }

    private static async Task Listen(Shell shell)
    {
        while (true)
        {
            try
            {
                await using var pipe = new NamedPipeServerStream(InstanceName, PipeDirection.In, 1, PipeTransmissionMode.Byte,
                    PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
                await pipe.WaitForConnectionAsync();
                using var limit = new CancellationTokenSource(3000);
                var buf = new byte[1000];
                var n = await pipe.ReadAsync(buf, limit.Token);
                var arg = Encoding.UTF8.GetString(buf, 0, n);
                shell.ShowWindow();
                shell.Open([arg]);
            }
            catch (Exception e)
            {
                Log.Write("Канал второго запуска: " + e.Message);
                await Task.Delay(1000);
            }
        }
    }
}
