namespace BotApp.Core;

// Ответы API бота «Тревоги» (bot/api.py, /api/v1/…)

public record AlertItem(string Key = "", string? OblastName = null, string? Title = null, string? Place = null, string? TypeName = null,
    string Level = "part", string? StartedAt = null)
{
    /// <summary>«Повітряна тривога: 🟡 Ніжинський район».</summary>
    public string Line => $"{TypeName}: {(Level == "whole" ? "🔴" : "🟡")} {Place ?? Title}";
}

/// <summary>Text — готовый текст бота: «тревог нет», ошибка источника, «не выбрана область».</summary>
public record AlertsResp(List<AlertItem>? Items = null, string Text = "", string? Source = null, string? Error = null);

public record Stats(int Days = 1, string Text = "");

/// <summary>Тревоги сейчас и статистика за сутки и за неделю.</summary>
public record AlertsPage(AlertsResp Now, Stats Day, Stats Week);

/// <summary>График одной очереди. Days: день → отрезки без света ["18:00", "21:00"]; дня нет — графика на него нет.</summary>
public record QueueDto(string? Src = null, string? Oblast = null, string? Name = null, string? Queue = null,
    Dictionary<string, List<List<string>>>? Days = null, List<string>? Manual = null, bool Main = false, bool Reference = false);

/// <summary>Edit — с этого ПК график можно исправить вручную.</summary>
public record PowerResp(List<QueueDto>? Queues = null, string Text = "", bool Edit = false);

public record Named(string Id = "", string Name = "");

public record MapTypes(List<Named>? Types = null);

public record PowerSource(string Src = "", string Name = "", string? Oblast = null)
{
    public string Title => (Oblast == null ? "" : Oblast + ": ") + Name;
}

public record Limits(int Oblasts = 5, int Power = 5, int Queues = 5);

/// <summary>Из чего выбирать в настройках чата — то же, что у кнопок бота.</summary>
public record ChatOptions(List<Named>? Oblasts = null, List<PowerSource>? Power = null, List<int>? Remind = null,
    List<string>? Summary = null, List<string>? Quiet = null, List<Named>? Types = null, Limits? Max = null);

public record ChatSettings(List<string>? Oblasts = null, Dictionary<string, List<List<string>>>? Raions = null, List<string>? RaionTyped = null,
    Dictionary<string, List<string>>? Power = null, int Remind = 0, int RemindUp = 0, string? Summary = null, string? Quiet = null,
    List<string>? Mute = null, string Text = "");

public record SettingsData(ChatOptions Options, ChatSettings Settings);

public record QueuesResp(List<string>? Queues = null);

public record Hromada(string Name = "", string Title = "");

public record Raion(string Name = "", List<Hromada>? Hromadas = null);

public record RaionsResp(List<Raion>? Raions = null);

public partial class BotApi
{
    public Task<AlertsResp> Alerts(CancellationToken ct = default) => Get<AlertsResp>("/alerts", ct: ct);
    public Task<Stats> Stats(int days, CancellationToken ct = default) => Get<Stats>($"/stats?days={days}", ct: ct);
    public Task<PowerResp> Power(CancellationToken ct = default) => Get<PowerResp>("/power", ct: ct);

    public Task<byte[]> Map(CancellationToken ct = default) => Image("/map.png", ct);
    public Task<byte[]> Map24(string type, CancellationToken ct = default) => Image("/map24.png" + (type == "" ? "" : "?type=" + E(type)), ct);
    public Task<byte[]> MapGif(CancellationToken ct = default) => Image("/map.gif", ct);
    public Task<MapTypes> MapTypes(CancellationToken ct = default) => Get<MapTypes>("/map24/types", ct: ct);

    public async Task<SettingsData> Settings(CancellationToken ct = default) =>
        new(await Get<ChatOptions>("/options", ct: ct).ConfigureAwait(false), await Get<ChatSettings>("/settings", ct: ct).ConfigureAwait(false));
    public Task<QueuesResp> Queues(string src, CancellationToken ct = default) => Get<QueuesResp>("/queues?src=" + E(src), wait: WaitLong, ct: ct);
    public Task<RaionsResp> Raions(string oblast, CancellationToken ct = default) => Get<RaionsResp>("/raions?oblast=" + E(oblast), wait: WaitLong, ct: ct);

    /// <summary>Сохранить изменённые поля (Draft.Changes).</summary>
    public Task<ChatSettings> SaveSettings(Dictionary<string, object?> changes) => Post<ChatSettings>("/settings", changes);

    /// <summary>Ручная правка графика на день; null — убрать её.</summary>
    public Task<PowerResp> SaveSvet(DateOnly day, List<Cut>? cuts) => Post<PowerResp>("/svet", new Dictionary<string, object?>
    {
        ["day"] = Schedule.Iso(day),
        ["intervals"] = cuts?.Select(c => new[] { Schedule.Hhmm(c.From), Schedule.Hhmm(c.To) }).ToList(),
    });

    private static partial string? ExplainOwn(int code, string err) => err switch
    {
        "link_required" or "bad_token" when code == 401 =>
            "Бот не принял токен. Ссылка действует несколько минут и один раз: отправьте /app add ПК ещё раз.",
        "read_only" => "Этому ПК разрешён только просмотр. Чтобы менять настройки, отправьте боту /app full ПК (имя — то, под которым ПК подключён).",
        "funnel_off" => "Доступ через интернет (Funnel) в боте выключен: на сервере не задан API_FUNNEL_URL.",
        "too_many_attempts" => "Слишком много неверных попыток с этого адреса, подождите 10 минут.",
        "chat_not_set_up" => "Чат ещё не настроен: отправьте боту /start и выберите область.",
        "map_unavailable" => "Карту сейчас не нарисовать, попробуйте через минуту.",
        "no_regions" => "Список районов сейчас недоступен, попробуйте позже.",
        _ when code == 400 => $"Бот не принял изменение ({err}).",
        _ => null,
    };
}
