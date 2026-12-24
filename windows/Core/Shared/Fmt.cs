using System.Globalization;

namespace BotApp.Core;

public static class Fmt
{
    /// <summary>Байты в «1.2 ГБ», как checks.fmt_bytes в боте.</summary>
    public static string Bytes(long n)
    {
        double v = n;
        foreach (var unit in new[] { "Б", "КБ", "МБ", "ГБ" })
        {
            if (v < 1024) return unit == "Б" ? $"{n} Б" : string.Create(CultureInfo.InvariantCulture, $"{v:0.0} {unit}");
            v /= 1024;
        }
        return string.Create(CultureInfo.InvariantCulture, $"{v:0.0} ТБ");
    }

    public static DateTimeOffset At(double ts) => DateTimeOffset.FromUnixTimeMilliseconds((long)(ts * 1000)).ToLocalTime();

    public static string Time(double? ts) => ts == null ? "—" : Time(At(ts.Value));

    public static string Time(DateTimeOffset t) => t.ToLocalTime().ToString("dd.MM HH:mm", CultureInfo.InvariantCulture);

    public static string Ago(double ts, DateTimeOffset now)
    {
        var m = (long)(now - DateTimeOffset.FromUnixTimeMilliseconds((long)(ts * 1000))).TotalMinutes;
        return m < 1 ? "только что" : m < 60 ? $"{m} мин" : m < 48 * 60 ? $"{m / 60} ч {m % 60} мин" : $"{m / 1440} дн";
    }

    /// <summary>1 новое, 2 новых… — форма слова для числа.</summary>
    public static string Plural(int n, string one, string few, string many)
    {
        int d = n % 10, h = n % 100;
        return d == 1 && h != 11 ? one : d is >= 2 and <= 4 && h is < 12 or > 14 ? few : many;
    }
}
