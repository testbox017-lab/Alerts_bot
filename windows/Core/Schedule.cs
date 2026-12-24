using System.Globalization;

namespace BotApp.Core;

/// <summary>Отрезок без света, минуты от полуночи; пока его правят, конец может быть раньше начала.</summary>
public record Cut(int From, int To)
{
    public bool Ok => From < To;
}

/// <summary>Что со светом сейчас: Off — нет; Until — когда изменится (null — по графику не видно).</summary>
public record PowerNow(bool Off, DateTimeOffset? Until);

/// <summary>График света: чистые функции, время киевское. То же, что Schedule.kt в приложении для Android.</summary>
public static class Schedule
{
    private static readonly TimeZoneInfo Kyiv = TimeZoneInfo.FindSystemTimeZoneById("Europe/Kyiv");

    public static DateTimeOffset InKyiv(DateTimeOffset t) => TimeZoneInfo.ConvertTime(t, Kyiv);

    public static DateOnly DayOf(DateTimeOffset t) => DateOnly.FromDateTime(InKyiv(t).DateTime);

    public static string Iso(DateOnly d) => d.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);

    public static string Hhmm(int minute) => $"{minute / 60:00}:{minute % 60:00}";

    /// <summary>«09:30» → 570, «24:00» → 1440.</summary>
    public static int Minute(string hhmm)
    {
        var p = hhmm.Split(':');
        return int.Parse(p[0], CultureInfo.InvariantCulture) * 60 + int.Parse(p[1], CultureInfo.InvariantCulture);
    }

    public static SortedDictionary<DateOnly, List<Cut>> Days(QueueDto q)
    {
        var res = new SortedDictionary<DateOnly, List<Cut>>();
        foreach (var (day, iv) in q.Days ?? []) res[DateOnly.Parse(day, CultureInfo.InvariantCulture)] = iv.Select(i => new Cut(Minute(i[0]), Minute(i[1]))).ToList();
        return res;
    }

    private static DateTimeOffset At(DateOnly day, int minute)
    {
        var t = (minute >= 1440 ? day.AddDays(1) : day).ToDateTime(TimeOnly.MinValue).AddMinutes(minute % 1440);
        return new(t, Kyiv.GetUtcOffset(t));
    }

    /// <summary>Отрезки всех дней подряд; через полночь — одним (22:00–24:00 и 00:00–02:00).</summary>
    private static List<(DateTimeOffset From, DateTimeOffset To)> Spans(QueueDto q)
    {
        var res = new List<(DateTimeOffset From, DateTimeOffset To)>();
        foreach (var s in Days(q).SelectMany(d => d.Value.Select(c => (From: At(d.Key, c.From), To: At(d.Key, c.To)))).OrderBy(s => s.From))
        {
            if (res.Count > 0 && s.From <= res[^1].To) { if (s.To > res[^1].To) res[^1] = (res[^1].From, s.To); }
            else res.Add(s);
        }
        return res;
    }

    public static PowerNow Now(QueueDto q, DateTimeOffset now)
    {
        foreach (var (from, to) in Spans(q))
        {
            if (from <= now && now < to) return new(true, to);
            if (from > now) return new(false, from);
        }
        return new(false, null);
    }

    /// <summary>Состояние очереди словами; null — утверждать нечего.</summary>
    public static string Text(QueueDto q, DateTimeOffset now)
    {
        if (q.Reference) return "График для справки: когда его применять, решает диспетчер.";
        var p = Now(q, now);
        var today = DayOf(now);
        if (p.Until is { } t)
        {
            var left = Span((long)Math.Ceiling((t - now).TotalMinutes));
            var clock = InKyiv(t).ToString(DayOf(t) == today ? "HH:mm" : "dd.MM HH:mm", CultureInfo.InvariantCulture);
            return p.Off ? $"🔴 Сейчас без света. До включения {left}, в {clock}" : $"🟢 Сейчас свет есть. До отключения {left}, в {clock}";
        }
        // графика на сегодня нет — не утверждаем, что свет есть
        return !Days(q).ContainsKey(today) ? "Графика на сегодня ещё нет" : "🟢 Сейчас свет есть, отключений дальше по графику не видно";
    }

    /// <summary>Длительность: «45 мин», «2 ч 5 мин», «3 д 4 ч».</summary>
    public static string Span(long minutes)
    {
        minutes = Math.Max(0, minutes);
        long d = minutes / 1440, h = minutes % 1440 / 60, m = minutes % 60;
        return d > 0 ? $"{d} д" + (h > 0 ? $" {h} ч" : "") : h > 0 ? $"{h} ч" + (m > 0 ? $" {m} мин" : "") : $"{m} мин";
    }

    public static string DayText(IReadOnlyList<Cut> cuts) =>
        cuts.Count == 0 ? "без отключений" : string.Join(", ", cuts.Select(c => $"{Hhmm(c.From)}–{Hhmm(c.To)}"));

    // ---------- ручная правка ----------

    /// <summary>По порядку, пересекающиеся и соседние — одним.</summary>
    public static List<Cut> Merged(IEnumerable<Cut> cuts)
    {
        var res = new List<Cut>();
        foreach (var c in cuts.OrderBy(c => c.From))
        {
            if (res.Count > 0 && c.From <= res[^1].To) res[^1] = new(res[^1].From, Math.Max(res[^1].To, c.To));
            else res.Add(c);
        }
        return res;
    }

    /// <summary>Новый отрезок: после последнего, по умолчанию вечером.</summary>
    public static Cut Next(IReadOnlyList<Cut> cuts)
    {
        var from = cuts.Count == 0 ? 18 * 60 : cuts.Max(c => c.To) is var last && last < 1440 ? last : 0;
        return new(from, Math.Min(from + 120, 1440));
    }
}
