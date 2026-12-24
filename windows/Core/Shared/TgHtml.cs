using System.Net;
using System.Text;
using System.Text.RegularExpressions;

namespace BotApp.Core;

[Flags]
public enum TextStyle { None = 0, Bold = 1, Italic = 2, Underline = 4, Strike = 8, Code = 16 }

/// <summary>Кусок текста одного вида; Url — ссылка (только https).</summary>
public record Span(string Text, TextStyle Style = TextStyle.None, string? Url = null);

/// <summary>HTML сообщений бота (теги Telegram, переводы строк — \n) → куски текста для экрана.</summary>
public static partial class TgHtml
{
    [GeneratedRegex("<(/?)([a-zA-Z][a-zA-Z0-9-]*)([^<>]*)>")]
    private static partial Regex TagRe();

    [GeneratedRegex("href\\s*=\\s*(?:\"([^\"]*)\"|'([^']*)')", RegexOptions.IgnoreCase)]
    private static partial Regex HrefRe();

    private static TextStyle StyleOf(string tag) => tag switch
    {
        "b" or "strong" => TextStyle.Bold,
        "i" or "em" => TextStyle.Italic,
        "u" or "ins" => TextStyle.Underline,
        "s" or "strike" or "del" => TextStyle.Strike,
        "code" or "pre" => TextStyle.Code,
        _ => TextStyle.None,
    };

    public static List<Span> Parse(string? html)
    {
        var res = new List<Span>();
        var open = new List<(string Tag, TextStyle Style, string? Url)>();
        var s = html ?? "";
        var pos = 0;

        void Text(string raw)
        {
            if (raw == "") return;
            var t = WebUtility.HtmlDecode(raw);
            var style = open.Aggregate(TextStyle.None, (a, o) => a | o.Style);
            var url = open.LastOrDefault(o => o.Url != null).Url;
            if (res.Count > 0 && res[^1].Style == style && res[^1].Url == url)
                res[^1] = res[^1] with { Text = res[^1].Text + t };
            else res.Add(new Span(t, style, url));
        }

        foreach (Match m in TagRe().Matches(s))
        {
            Text(s[pos..m.Index]);
            pos = m.Index + m.Length;
            var tag = m.Groups[2].Value.ToLowerInvariant();
            if (tag == "br") { Text("\n"); continue; }
            if (m.Groups[1].Value == "/")
            {
                var i = open.FindLastIndex(o => o.Tag == tag);
                if (i >= 0) open.RemoveAt(i);
                continue;
            }
            string? url = null;
            if (tag == "a")
            {
                var h = HrefRe().Match(m.Groups[3].Value);
                var v = WebUtility.HtmlDecode(h.Groups[1].Success ? h.Groups[1].Value : h.Groups[2].Value);
                if (IsWebLink(v)) url = v;
            }
            open.Add((tag, StyleOf(tag), url));
        }
        Text(s[pos..]);
        return res;
    }

    public static bool IsWebLink(string? url) =>
        Uri.TryCreate(url, UriKind.Absolute, out var u) && u.Scheme == "https" && u.Host != "";

    public static string Plain(string? html) =>
        Parse(html).Aggregate(new StringBuilder(), (b, x) => b.Append(x.Text)).ToString();
}
