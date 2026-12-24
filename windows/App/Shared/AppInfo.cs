using System.IO;
using System.Reflection;
using BotApp.Core;

namespace BotApp.Win;

public static class AppInfo
{
    /// <summary>Имя приложения для Windows; такое же Velopack пишет в ярлык.</summary>
    public const string Aumid = "velopack." + Brand.PackId;

    public const string Title = Brand.Title;

    /// <summary>Значок из ресурсов этого .exe. Не поле: адреса pack:// понятны только после запуска WPF.</summary>
    public static Uri Icon => new($"pack://application:,,,/{Brand.Exe};component/icon.ico");

    public static string Version { get; } =
        typeof(AppInfo).Assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion ?? "?";

    public static string Exe => Environment.ProcessPath!;

    /// <summary>Настройки и история — не в папке установки: её меняет обновление.</summary>
    public static string DataDir { get; } =
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), Brand.DataName);
}

/// <summary>Журнал сбоев в папке данных. Токена в нём нет: Connection его не печатает.</summary>
public static class Log
{
    private const long Max = 500_000;
    private static readonly Lock Gate = new();

    public static string File => Path.Combine(AppInfo.DataDir, "log.txt");

    public static void Write(string text)
    {
        lock (Gate)
        {
            try
            {
                Directory.CreateDirectory(AppInfo.DataDir);
                if (new FileInfo(File) is { Exists: true, Length: > Max }) System.IO.File.Move(File, File + ".old", true);
                System.IO.File.AppendAllText(File, $"{DateTime.Now:yyyy-MM-dd HH:mm:ss} {AppInfo.Version} {text}\n");
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        }
    }
}
