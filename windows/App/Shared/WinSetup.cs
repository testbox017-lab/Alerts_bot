using System.IO;
using Microsoft.Win32;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Записи в реестре текущего пользователя (права администратора не нужны): имя и значок в уведомлениях, протокол
/// приложения для нажатия на уведомление, автозапуск.</summary>
public static class WinSetup
{
    private const string AumidKey = @"Software\Classes\AppUserModelId\" + AppInfo.Aumid;
    private const string ProtocolKey = @"Software\Classes\" + Brand.Scheme;
    private const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string RunName = Brand.DataName;

    private static string RunCommand => $"\"{AppInfo.Exe}\" --tray";

    public static void Register()
    {
        using (var k = Registry.CurrentUser.CreateSubKey(AumidKey))
        {
            k.SetValue("DisplayName", AppInfo.Title);
            k.SetValue("IconUri", Path.Combine(AppContext.BaseDirectory, "icon.png"));
        }
        using (var k = Registry.CurrentUser.CreateSubKey(ProtocolKey))
        {
            k.SetValue("", "URL:" + AppInfo.Title);
            k.SetValue("URL Protocol", "");
            using var cmd = k.CreateSubKey(@"shell\open\command");
            cmd.SetValue("", $"\"{AppInfo.Exe}\" \"%1\"");
        }
        if (Autostart) Autostart = true;   // приложение могли переставить в другую папку — путь обновляется
    }

    public static bool Autostart
    {
        get
        {
            using var k = Registry.CurrentUser.OpenSubKey(RunKey);
            return k?.GetValue(RunName) != null;
        }
        set
        {
            using var k = Registry.CurrentUser.CreateSubKey(RunKey);
            if (value) k.SetValue(RunName, RunCommand);
            else k.DeleteValue(RunName, throwOnMissingValue: false);
        }
    }

    /// <summary>При удалении приложения. Настройки в %APPDATA% остаются.</summary>
    public static void RemoveAll()
    {
        try
        {
            Autostart = false;
            Registry.CurrentUser.DeleteSubKeyTree(ProtocolKey, throwOnMissingSubKey: false);
            Registry.CurrentUser.DeleteSubKeyTree(AumidKey, throwOnMissingSubKey: false);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or System.Security.SecurityException) { }
    }
}
