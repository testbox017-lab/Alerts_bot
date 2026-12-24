using System.Xml.Linq;

namespace BotApp.Core;

/// <summary>Что показать из пришедшей порции: сами уведомления или одно общее; Remove — какие убрать из центра.</summary>
public record ToastPlan(List<Note> Show, string? Summary, bool Silent, List<string> Remove)
{
    /// <summary>Больше стольких сразу (ПК проснулся) — одно общее уведомление.</summary>
    public const int MaxAtOnce = 3;

    /// <param name="notes">По порядку, старые первыми.</param>
    /// <param name="off">Выключенные виды: только в историю.</param>
    public static ToastPlan For(IReadOnlyList<Note> notes, ISet<string> off, bool paused)
    {
        // У одной проблемы важно последнее: тревога и её «✅» в одной порции — только «✅»
        var last = notes.Where((n, i) => n.Key == "" || !notes.Skip(i + 1).Any(x => x.Key == n.Key)).ToList();
        var show = paused ? [] : last.Where(n => !off.Contains(n.Cat)).ToList();
        // «✅» скрыто (вид выключен или пауза) — свою тревогу из центра уведомлений всё равно убирает
        var remove = last.Where(n => n.Category.Clears && n.Key != "" && !show.Contains(n)).Select(n => n.Tag).ToList();
        if (show.Count <= MaxAtOnce) return new(show, null, false, remove);
        var alarms = show.Count(n => n.Category.Alarm);
        var n = show.Count;
        var text = $"{n} {Fmt.Plural(n, "новое сообщение", "новых сообщения", "новых сообщений")}"
                   + (alarms > 0 ? $", тревог: {alarms}" : "");
        // «✅» внутри общего уведомления сам не покажется, а его прежняя тревога в центре уведомлений уже неправда
        remove.AddRange(show.Where(x => x.Category.Clears && x.Key != "").Select(x => x.Tag));
        return new([], text, show.All(x => x.Silent), remove);
    }
}

/// <summary>Вид уведомления. Sticky — важное не гаснет, пока его не закроют; Sound — Id из ToastXml.Sounds.</summary>
public record ToastLook(bool Sticky = false, string Sound = "");

public static class ToastXml
{
    /// <summary>Звуки Windows: их мелодии пользователь меняет в параметрах самой Windows.</summary>
    public static readonly (string Id, string Label)[] Sounds =
        [("", "Обычный"), ("IM", "Сообщение"), ("Mail", "Письмо"), ("Reminder", "Напоминание"), ("SMS", "СМС"),
         ("Looping.Alarm", "Будильник, долгий"), ("Looping.Alarm5", "Сирена, долгая"), ("none", "Без звука")];

    private const int TextMax = 400;

    public static string Build(Note n, ToastLook? look = null)
    {
        look ??= new();
        return Toast(OpenUri(n.Id), n.Head, n.Text, n.Category.Icon + " " + n.Category.Label, n.Silent ? "none" : look.Sound,
            look.Sticky && n.Category.Alarm && !n.Silent, n.Ts);
    }

    public static string Summary(string text, bool silent, string sound = "") =>
        Toast($"{Brand.Scheme}://open?screen=notes", "🔔 " + text, "Нажмите, чтобы посмотреть все", "", silent ? "none" : sound);

    public static string OpenUri(long id) => $"{Brand.Scheme}://open?id={id}";

    private static string Toast(string launch, string head, string text, string from, string sound, bool sticky = false, double ts = 0)
    {
        if (text.Length > TextMax) text = text[..(TextMax - 1)] + "…";
        var binding = new XElement("binding", new XAttribute("template", "ToastGeneric"),
            new XElement("text", Clean(head)), text == "" ? null : new XElement("text", Clean(text)),
            from == "" ? null : new XElement("text", new XAttribute("placement", "attribution"), Clean(from)));
        var toast = new XElement("toast", new XAttribute("activationType", "protocol"), new XAttribute("launch", launch),
            new XElement("visual", binding));
        // время сообщения, а не показа: после сна ПК это не одно и то же
        if (ts > 0) toast.Add(new XAttribute("displayTimestamp", DateTimeOffset.FromUnixTimeSeconds((long)ts).ToString("yyyy-MM-ddTHH:mm:ssZ")));
        // Без кнопки Windows может не посчитать уведомление напоминанием, и оно погаснет
        if (sticky)
            toast.Add(new XAttribute("scenario", "reminder"), new XElement("actions", new XElement("action",
                new XAttribute("activationType", "system"), new XAttribute("arguments", "dismiss"), new XAttribute("content", "Закрыть"))));
        if (sound == "none") toast.Add(new XElement("audio", new XAttribute("silent", "true")));
        else if (sound != "")
        {
            var audio = new XElement("audio", new XAttribute("src", "ms-winsoundevent:Notification." + sound));
            if (sound.StartsWith("Looping."))   // долгий звук Windows играет, только пока висит долгое уведомление
            {
                toast.Add(new XAttribute("duration", "long"));
                audio.Add(new XAttribute("loop", "true"));
            }
            toast.Add(audio);
        }
        return toast.ToString(SaveOptions.DisableFormatting);
    }

    /// <summary>Знаки, недопустимые в XML (управляющие, половинки эмодзи после обрезки), — убрать.</summary>
    private static string Clean(string s)
    {
        var b = new System.Text.StringBuilder(s.Length);
        for (var i = 0; i < s.Length; i++)
        {
            if (i + 1 < s.Length && char.IsSurrogatePair(s[i], s[i + 1])) { b.Append(s[i]).Append(s[++i]); continue; }
            if (System.Xml.XmlConvert.IsXmlChar(s[i])) b.Append(s[i]);
        }
        return b.ToString();
    }

    /// <summary>Разобрать ссылку приложения. Она приходит извне: понимаем только «открыть уведомление» и «историю».</summary>
    public static (long? Id, string? Screen)? ParseOpen(string? uri)
    {
        if (!Uri.TryCreate(uri, UriKind.Absolute, out var u) || u.Scheme != Brand.Scheme || u.Host != "open") return null;
        foreach (var p in u.Query.TrimStart('?').Split('&'))
        {
            if (p.StartsWith("id=") && long.TryParse(p[3..], out var id)) return (id, null);
            if (p == "screen=notes") return (null, "notes");
        }
        return (null, null);
    }
}
