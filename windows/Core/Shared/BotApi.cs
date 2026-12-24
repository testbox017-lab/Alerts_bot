using System.Net;
using System.Text.Json;

namespace BotApp.Core;

/// <summary>Ошибка, понятная человеку. Code — ответ сервера, 0 — ответа не было (нет связи), −1 — непонятный ответ.</summary>
public class ApiError(string message, int code = 0, bool denied = false, string err = "") : Exception(message)
{
    public int Code { get; } = code;

    /// <summary>Токен отверг сам бот. Код 401 бывает и у страницы прокси или входа в Wi-Fi: тогда токен ещё годен.</summary>
    public bool Denied { get; } = denied;

    /// <summary>Поле error из ответа бота.</summary>
    public string Err { get; } = err;
}

/// <summary>Запросы к API бота. Здесь — общее; сами методы и тексты ошибок этого бота — в Api.cs.</summary>
public partial class BotApi(Connection conn, Offline? offline = null, bool savedOnly = false, Action? onDenied = null)
{
    // Сколько ждать ответа, с: обычный запрос; картинка или долгий расчёт
    private const int Wait = 20, WaitLong = 60;

    /// <summary>Версия приложения для заголовка User-Agent.</summary>
    public static string Version { get; set; } = "dev";

    // Без переадресаций: токен не должен уйти на другой адрес
    private static readonly HttpClient Http = new(new SocketsHttpHandler
    {
        ConnectTimeout = TimeSpan.FromSeconds(10),
        AllowAutoRedirect = false,
        PooledConnectionLifetime = TimeSpan.FromMinutes(5),
        AutomaticDecompression = DecompressionMethods.None,
    })
    { Timeout = Timeout.InfiniteTimeSpan };

    public string Url => conn.Url;

    /// <summary>Для Saved(): время самого старого из прочитанных ответов.</summary>
    public DateTimeOffset SavedAt { get; private set; } = DateTimeOffset.MaxValue;

    /// <summary>Тот же бот, но ответы — последние сохранённые на ПК, без сети (нет такого — NotSaved).</summary>
    public BotApi Saved() => new(conn, offline, savedOnly: true);

    /// <param name="body">Тело POST (JSON); null — GET.</param>
    private async Task<byte[]> Bytes(string path, object? body = null, int wait = Wait, CancellationToken ct = default)
    {
        if (savedOnly)
        {
            if (body != null || offline == null) throw new NotSaved();
            var r = offline.Get(path);
            if (r.At < SavedAt) SavedAt = r.At;
            return r.Body;
        }
        var url = conn.Url + "/api/v1" + path + (Brand.Query == "" ? "" : (path.Contains('?') ? "&" : "?") + Brand.Query);
        using var req = new HttpRequestMessage(body == null ? HttpMethod.Get : HttpMethod.Post, url);
        req.Headers.Authorization = new("Bearer", conn.Token);
        req.Headers.TryAddWithoutValidation("User-Agent", $"{Brand.Exe}-Windows/{Version}");
        req.Headers.TryAddWithoutValidation("Accept", "application/json, image/*");
        if (body != null)
        {
            req.Content = new ByteArrayContent(Json.Write(body));
            req.Content.Headers.ContentType = new("application/json");
        }
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(ct);
        limit.CancelAfter(TimeSpan.FromSeconds(wait));
        try
        {
            using var resp = await Http.SendAsync(req, limit.Token).ConfigureAwait(false);
            var data = await resp.Content.ReadAsByteArrayAsync(limit.Token).ConfigureAwait(false);
            if (resp.IsSuccessStatusCode) return data;
            var code = (int)resp.StatusCode;
            // «Отозван» — только ответ самого бота (JSON с error), а не страница прокси
            var err = ErrorText(data);
            var denied = code == 401 && err != null;
            if (denied) onDenied?.Invoke();
            throw new ApiError(code == 401 && !denied ? "Ответил не бот, а прокси или страница входа в сеть. Проверьте интернет на ПК."
                : Explain(code, err ?? ""), code, denied, err ?? "");
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested)
        {
            // Соединиться не вышло за ConnectTimeout (так бывает с выключенным Tailscale): до ожидания ответа не дошло
            throw new ApiError(limit.IsCancellationRequested ? $"Бот не ответил за {wait} с." : $"Нет связи с ботом. {Hint}");
        }
        catch (Exception e) when (e is HttpRequestException or IOException)
        {
            throw new ApiError($"Нет связи с ботом ({e.InnerException?.Message ?? e.Message}). {Hint}");
        }
    }

    private string Hint => conn.Url.StartsWith("https://") ? "Есть ли интернет на ПК?" : "Включён ли Tailscale на этом ПК?";

    private static string? ErrorText(byte[] body)
    {
        try
        {
            using var d = JsonDocument.Parse(body);
            return d.RootElement.TryGetProperty("error", out var e) ? e.GetString() : null;
        }
        catch (Exception e) when (e is JsonException or InvalidOperationException) { return null; }
    }

    private static T Read<T>(byte[] b) where T : class
    {
        try { return Json.Read<T>(b) ?? throw new JsonException("пусто"); }
        catch (JsonException e) { throw new ApiError("Непонятный ответ бота: " + e.Message, -1); }
    }

    private async Task<T> Get<T>(string path, int wait = Wait, bool keep = true, CancellationToken ct = default) where T : class
    {
        var b = await Bytes(path, wait: wait, ct: ct).ConfigureAwait(false);
        var res = Read<T>(b);
        if (keep && !savedOnly) offline?.Put(path, b);
        return res;
    }

    /// <summary>Изменение. Сам запрос не повторяется: неизвестно, дошёл ли первый.</summary>
    private async Task<T> Post<T>(string path, object body, int wait = Wait, CancellationToken ct = default) where T : class =>
        Read<T>(await Bytes(path, body, wait, ct).ConfigureAwait(false));

    private async Task<byte[]> Image(string path, CancellationToken ct)
    {
        var b = await Bytes(path, wait: WaitLong, ct: ct).ConfigureAwait(false);
        if (b.Length < 8 || b[0] != 0x89 && b[0] != (byte)'G') throw new ApiError("Бот прислал не картинку.", -1);
        if (!savedOnly) offline?.Put(path, b);
        return b;
    }

    /// <summary>Повторить, если ответа не было. Только для запросов, повтор которых бот узнаёт.</summary>
    public static async Task<T> RetryNet<T>(Func<Task<T>> call, int times = 3, int pauseMs = 1500, CancellationToken ct = default)
    {
        for (var i = 1; ; i++)
        {
            try { return await call().ConfigureAwait(false); }
            catch (ApiError e) when (e.Code == 0 && i < times) { await Task.Delay(pauseMs, ct).ConfigureAwait(false); }
        }
    }

    private static string E(string s) => Uri.EscapeDataString(s);

    // ---------- есть у каждого бота ----------

    public Task<Me> Me(CancellationToken ct = default) => Get<Me>("/me", keep: false, ct: ct);
    public Task<LinkResp> Link(CancellationToken ct = default) => Post<LinkResp>("/link", new { }, ct: ct);
    public Task Logout(CancellationToken ct = default) => Bytes("/logout", new { }, wait: 8, ct: ct);

    /// <summary>Новое в ленте. longPoll — сколько секунд бот может ждать, пока оно не появится.</summary>
    public Task<EventsResp> Events(long? after, int longPoll = 0, CancellationToken ct = default) =>
        Get<EventsResp>("/events" + (after == null ? "" : $"?after={after}" + (longPoll > 0 ? $"&wait={longPoll}" : "")),
            wait: Wait + longPoll, keep: false, ct: ct);

    private static string Explain(int code, string err) => ExplainOwn(code, err) ?? code switch
    {
        401 => $"Бот не принял токен: подключите ПК заново ({Brand.AddCommand} в боте).",
        403 => "Бот запретил это" + (err == "" ? "." : $" ({err})."),
        404 => "Бот старой версии и этого ещё не умеет. Обновите бота.",
        429 => "Слишком много запросов, подождите пару минут.",
        502 or 503 or 504 => "Бот сейчас не отвечает, возможно, обновляется. Попробуйте через минуту.",
        _ => $"Ошибка бота {code}" + (err == "" ? "" : ": " + err),
    };

    /// <summary>Тексты для ошибок именно этого бота; null — общий текст.</summary>
    private static partial string? ExplainOwn(int code, string err);
}
