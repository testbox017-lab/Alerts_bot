using System.Windows;
using System.Windows.Interop;
using BotApp.Core;
using Windows.Security.Credentials.UI;

namespace BotApp.Win;

/// <summary>Windows Hello (лицо, отпечаток, PIN) при открытии окна и перед изменениями: за разблокированный ПК мог
/// сесть кто угодно. Удачная проверка избавляет изменения от вопроса на пять минут.</summary>
public static class Hello
{
    private const long KeepMs = 5 * 60_000;
    private static long? _okAt;

    /// <summary>Почему Hello нельзя спросить (null — можно) и временно ли это. Подменяется в Shots.</summary>
    public static Func<Task<(string? No, bool Temporary)>> State { get; set; } = ReadState;

    /// <summary>Само окно Windows: null — это хозяин, иначе — почему нет. Подменяется в Shots.</summary>
    public static Func<Window, string, Task<string?>> Request { get; set; } = RequestWindows;

    public static async Task<string?> Unavailable() => (await State()).No;

    private static async Task<(string?, bool)> ReadState()
    {
        try
        {
            return await UserConsentVerifier.CheckAvailabilityAsync() switch
            {
                UserConsentVerifierAvailability.Available => (null, false),
                UserConsentVerifierAvailability.DisabledByPolicy => ("Windows Hello запрещён настройками этого ПК", false),
                UserConsentVerifierAvailability.DeviceBusy => ("Windows Hello сейчас занят", true),
                _ => ("Windows Hello на этом ПК не настроен", false),
            };
        }
        catch (Exception e)
        {
            Log.Write("Windows Hello: " + e.Message);
            return ("Windows Hello не отвечает", true);
        }
    }

    /// <summary>Спросить, если это включено. null — можно продолжать, иначе — почему нет.</summary>
    public static async Task<string?> Check(Window owner, Settings s)
    {
        if (s.Hello == false || Environment.TickCount64 - _okAt < KeepMs) return null;
        if (await Unavailable() is { } no) return s.Hello == null ? null : no + ". Проверку можно выключить в «Настройках».";
        return await Ask(owner, "Подтвердите изменение");
    }

    public static async Task<string?> Ask(Window owner, string message)
    {
        var no = await Request(owner, message);
        if (no == null) _okAt = Environment.TickCount64;
        return no;
    }

    private static async Task<string?> RequestWindows(Window owner, string message)
    {
        try
        {
            var r = await UserConsentVerifierInterop.RequestVerificationForWindowAsync(new WindowInteropHelper(owner).Handle, message);
            return r == UserConsentVerificationResult.Verified ? null : "Windows Hello не подтвердил, что это вы.";
        }
        catch (Exception e)
        {
            Log.Write("Windows Hello: " + e.Message);
            return "Windows Hello не сработал: " + e.Message;
        }
    }
}
