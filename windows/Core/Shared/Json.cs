using System.Text.Json;

namespace BotApp.Core;

// Ответы API, одинаковые у всех ботов. Имена полей — snake_case; чего приложение не знает, пропускается.

/// <summary>Кто мы для бота. Level — full (можно менять) или read; у бота без уровней его нет.</summary>
public record Me(string Device = "", string? Level = null, string? Version = null)
{
    public bool CanEdit => Level is null or "full";
}

public record LinkResp(string Token = "");

/// <summary>Сообщение бота из ленты /events.</summary>
public record BotEvent(long Id = 0, double Ts = 0, bool Silent = false, string? Head = null, string? Text = null,
    string? Cat = null, string? Open = null, string? Key = null);

public record EventsResp(List<BotEvent>? Events = null, long Last = 0, bool More = false, bool Reset = false);

public static class Json
{
    public static readonly JsonSerializerOptions Options = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    public static T? Read<T>(ReadOnlySpan<byte> data) => JsonSerializer.Deserialize<T>(data, Options);

    public static byte[] Write<T>(T value) => JsonSerializer.SerializeToUtf8Bytes(value, Options);
}
