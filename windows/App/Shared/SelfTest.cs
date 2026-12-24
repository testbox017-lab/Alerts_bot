using System.IO;
using System.Net.Http;
using System.Text;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Приложение.exe --selftest файл: проверка установленного приложения (в CI): сеть, шифрование, реестр, уведомления,
/// окно. Сборка бывает зелёной, а установленное приложение — нет.</summary>
public static class SelfTest
{
    /// <summary>Приложение.exe --selfupdate файл: обновиться тем же кодом, что и кнопка, с локального адреса.</summary>
    public static int Update(string report)
    {
        try
        {
            // адрес — не из командной строки: её может передать нажатие на чужую ссылку приложения
            var source = Environment.GetEnvironmentVariable("BOTAPP_TEST_UPDATES") ?? throw new InvalidOperationException("Нет адреса");
            if (!new Uri(source).IsLoopback) throw new InvalidOperationException("Только с этого же ПК");
            var u = new Updates(source);
            if (!Task.Run(u.Check).GetAwaiter().GetResult()) throw new InvalidOperationException("Новой версии нет");
            File.WriteAllText(report, $"OK {AppInfo.Version} → {u.Found!.TargetFullRelease.Version}, скачать {u.DownloadSize} из {u.Found.TargetFullRelease.Size}\n");
            Task.Run(() => u.Install(() => { })).GetAwaiter().GetResult();   // закрывает этот процесс сам
            return 0;
        }
        catch (Exception e)
        {
            File.AppendAllText(report, "FAIL " + e);
            return 1;
        }
    }

    public static int Run(string report)
    {
        var lines = new StringBuilder();
        var failed = false;
        void Step(string name, Func<string> run)
        {
            try { lines.AppendLine($"OK   {name}: {run()}"); }
            catch (Exception e) { failed = true; lines.AppendLine($"FAIL {name}: {e}"); }
            File.WriteAllText(report, lines.ToString());   // после каждого шага: упадём совсем — видно, где
        }
        void Check(bool ok, string what) { if (!ok) throw new InvalidOperationException(what); }

        Step("версия", () => $"{AppInfo.Version}, {AppInfo.Exe}, установлено: {new Updates().Installed}");
        Step("https", () =>
        {
            using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(30) };
            using var r = http.GetAsync(Brand.Repo).GetAwaiter().GetResult();
            return r.EnsureSuccessStatusCode().StatusCode.ToString();
        });
        Step("dpapi", () =>
        {
            var enc = Settings.Protect("токен_123");
            Check(!enc.Contains("токен") && Settings.Unprotect(enc) == "токен_123", "расшифровалось не то");
            return "ok";
        });
        Step("json", () =>
        {
            Check(Json.Read<EventsResp>("""{"events":[{"id":5,"head":"й"}],"last":5}"""u8)!.Events![0].Head == "й", "разбор");
            return "ok";
        });
        Step("реестр", () =>
        {
            WinSetup.Register();
            var was = WinSetup.Autostart;
            WinSetup.Autostart = true;
            Check(WinSetup.Autostart, "автозапуск не включился");
            WinSetup.Autostart = was;
            return "ok";
        });
        Step("уведомление", () =>
        {
            var alarm = new Note(1, 0, "alert", "🚨 Проверка из CI", "Первое уведомление", Key: "selftest");
            Toaster.Show(ToastPlan.For([alarm], new HashSet<string>(), false));
            Toaster.Show(ToastPlan.For([alarm with { Id = 2, Head = "✅ Проверка: замена" }], new HashSet<string>(), false));
            var n = 0;
            for (var i = 0; i < 20 && n == 0; i++) { Thread.Sleep(250); n = Toaster.Count(alarm.Tag); }
            Check(n == 1, $"в центре уведомлений {n}, а нужно 1: второе с тем же ключом заменяет первое");
            Toaster.Remove(alarm.Tag);
            return "состояние: " + (Toaster.Blocked() ?? "разрешены");
        });
        Step("Windows Hello", () => Task.Run(Hello.Unavailable).GetAwaiter().GetResult() ?? "настроен");
        if (Environment.GetEnvironmentVariable("CI") == "true")
            Step("незакрывающаяся тревога", () =>   // CI снимет экран позже: она должна ещё быть на нём
            {
                var n = new Note(3, 0, "alert", "🚨 Проверка: важное", "Не должно погаснуть само", Key: "selftest-sticky");
                Toaster.Show(ToastXml.Build(n, new ToastLook(true, "Reminder")), n.Tag);
                return "показана";
            });
        Step("окно", () =>
        {
            var dir = Directory.CreateTempSubdirectory("botapp-selftest").FullName;
            var app = new App();
            app.InitializeComponent();
            var shell = new Shell(app, dir);
            shell.Start(showWindow: true);
            Check(shell.Window!.IsVisible && shell.Window.Page is SetupPage, "нет экрана подключения");
            shell.Quit();
            Directory.Delete(dir, true);
            return "ok";
        });
        lines.AppendLine(failed ? "ИТОГ: FAIL" : "ИТОГ: OK");
        File.WriteAllText(report, lines.ToString());
        return failed ? 1 : 0;
    }
}
