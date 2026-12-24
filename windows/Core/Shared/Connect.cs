using System.Text.RegularExpressions;

namespace BotApp.Core;

/// <summary>Адрес API бота и токен устройства.</summary>
public record Connection(string Url, string Token)
{
    public override string ToString() => $"Connection({Url})";   // токен не должен попасть в журнал
}

/// <summary>Ссылка из бота (/app add): схема://link?t=токен&amp;u=…&amp;f=…. f — публичный адрес Tailscale Funnel, u — адрес в
/// сети Tailscale.</summary>
public static partial class ConnectLink
{
    private static readonly Regex LinkRe = new(Regex.Escape(Brand.LinkScheme) + "://link/?\\?[^\\s<>\"]+");

    [GeneratedRegex("^[A-Za-z0-9_\\-]{10,200}$")]
    private static partial Regex TokenRe();

    public static bool ValidToken(string? t) => t != null && TokenRe().IsMatch(t);

    /// <summary>Найти ссылку в скопированном тексте (могли скопировать всё сообщение). viaTailscale — ходить по адресу
    /// Tailscale; иначе через Funnel. Null и причина — подключиться нельзя.</summary>
    public static Connection? Parse(string? text, bool viaTailscale, out string error)
    {
        error = "";
        var m = LinkRe.Match(text ?? "");
        if (!m.Success)
        {
            error = $"В буфере обмена нет ссылки из бота. Отправьте боту {Brand.AddCommand} и нажмите на ссылку под QR-кодом.";
            return null;
        }
        var q = new Dictionary<string, string>();
        var raw = m.Value.Replace("&amp;", "&");
        foreach (var part in raw[(raw.IndexOf('?') + 1)..].Split('&'))
        {
            var i = part.IndexOf('=');
            if (i > 0) q[part[..i]] = Uri.UnescapeDataString(part[(i + 1)..]);
        }
        var want = viaTailscale ? "u" : "f";
        if (!q.ContainsKey(want))
        {
            error = viaTailscale ? "В ссылке нет адреса Tailscale: снимите галочку ниже."
                : "В ссылке нет адреса Funnel: доступ через интернет в боте не включён (API_FUNNEL_URL)." +
                  (Brand.HasTailscale ? " Можно подключиться через Tailscale, если он стоит на этом ПК." : "");
            return null;
        }
        var url = NormalizeUrl(q[want], httpsOnly: !viaTailscale);
        var token = q.GetValueOrDefault("t");
        if (url == null || !ValidToken(token))
        {
            error = "Ссылка повреждена: скопируйте её из Telegram ещё раз.";
            return null;
        }
        return new Connection(url, token!);
    }

    /// <summary>http(s)://хост[:порт][/путь] без завершающего «/»; null — не адрес.</summary>
    public static string? NormalizeUrl(string? raw, bool httpsOnly)
    {
        var s = (raw ?? "").Trim().TrimEnd('/');
        if (!Uri.TryCreate(s, UriKind.Absolute, out var u) || u.Host == "" || u.UserInfo != "" || u.Query != "" || u.Fragment != "") return null;
        return u.Scheme == "https" || (u.Scheme == "http" && !httpsOnly) ? s : null;
    }

    /// <summary>Подключиться: токен из QR-кода сразу меняется на постоянный (бот удаляет сообщение с QR), потом
    /// проверяется.</summary>
    public static async Task<(Connection Conn, Me Me)> ConnectAsync(Connection c, CancellationToken ct = default)
    {
        var r = await BotApi.RetryNet(() => new BotApi(c).Link(ct), ct: ct);
        if (ValidToken(r.Token)) c = c with { Token = r.Token };
        return (c, await BotApi.RetryNet(() => new BotApi(c).Me(ct), ct: ct));
    }
}
