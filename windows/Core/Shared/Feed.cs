namespace BotApp.Core;

public enum FeedState { Starting, Ok, OldBot, NoLink, Denied }

/// <summary>Сообщения одного опроса. History — прежние, при первом подключении: только в историю.</summary>
public record Batch(List<Note> Notes, bool History = false);

/// <summary>Опрос бота из трея: что нового. Раз в 30 с; с Brand.LongPoll — без пауз, а ждёт сам бот. Нет связи — реже.</summary>
public class Feed(BotApi api, Func<long?> loadLast, Action<long> saveLast, Action<Batch> onNotes, int longPoll)
{
    public static readonly TimeSpan Every = TimeSpan.FromSeconds(30);

    /// <summary>Сообщение старше этого срока после простоя (ПК спал, не было связи) показывается без звука.</summary>
    public static readonly TimeSpan Late = TimeSpan.FromMinutes(10);

    private static readonly TimeSpan[] Slow = [TimeSpan.FromMinutes(1), TimeSpan.FromMinutes(2), TimeSpan.FromMinutes(5)];
    private static readonly TimeSpan[] SlowLong =
        [TimeSpan.FromSeconds(5), TimeSpan.FromSeconds(15), TimeSpan.FromSeconds(30), TimeSpan.FromMinutes(1), TimeSpan.FromMinutes(2)];

    private readonly SemaphoreSlim _wake = new(0, 1);
    private CancellationTokenSource? _asking;
    private long? _okTick;
    private int _fails;

    public FeedState State { get; private set; } = FeedState.Starting;
    public string? Error { get; private set; }
    public DateTimeOffset? OkAt { get; private set; }

    /// <summary>Состояние могло поменяться (не из потока окна).</summary>
    public event Action? Changed;

    /// <summary>Спросить сейчас: ПК проснулся, появилась сеть, «Проверить сейчас». Идущее ожидание прерывается: после сна
    /// его соединение уже мертво.</summary>
    public void Wake()
    {
        try { _wake.Release(); } catch (SemaphoreFullException) { }
        try { Volatile.Read(ref _asking)?.Cancel(); } catch (ObjectDisposedException) { }
    }

    public async Task Run(CancellationToken ct)
    {
        while (!ct.IsCancellationRequested)
        {
            await Step(ct).ConfigureAwait(false);
            if (State == FeedState.Denied) return;   // токен отозван: слать запросы дальше незачем
            await _wake.WaitAsync(Pause, ct).ConfigureAwait(false);
        }
    }

    public TimeSpan Pause
    {
        get
        {
            var slow = longPoll > 0 && State != FeedState.OldBot ? SlowLong : Slow;
            return _fails > 0 ? slow[Math.Min(_fails, slow.Length) - 1] : longPoll > 0 && State == FeedState.Ok ? TimeSpan.FromSeconds(1) : Every;
        }
    }

    /// <summary>Один опрос.</summary>
    public async Task Step(CancellationToken ct = default)
    {
        using var asking = CancellationTokenSource.CreateLinkedTokenSource(ct);
        Volatile.Write(ref _asking, asking);
        try
        {
            await Events(asking.Token).ConfigureAwait(false);
            State = FeedState.Ok;
            _fails = 0;
            Error = null;
            OkAt = DateTimeOffset.Now;
            _okTick = Environment.TickCount64;
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested) { return; }   // Wake: сразу спросим снова
        catch (ApiError e)
        {
            Error = e.Message;
            _fails++;
            // /events нет только у старого бота; чужой 404 с ответом бота («чат не настроен») — не об этом
            State = e.Denied ? FeedState.Denied : e.Code == 404 && e.Err is "" or "not found" or "not_found" ? FeedState.OldBot : FeedState.NoLink;
        }
        finally { Volatile.Write(ref _asking, null); }
        Changed?.Invoke();
    }

    private async Task Events(CancellationToken ct)
    {
        if (loadLast() == null)
        {
            await History(ct).ConfigureAwait(false);
            return;
        }
        while (true)
        {
            var after = loadLast() ?? 0;
            // первый запрос и запрос после сбоя — без ожидания: состояние связи нужно сразу
            var r = await api.Events(after, _fails == 0 && State == FeedState.Ok ? longPoll : 0, ct).ConfigureAwait(false);
            if (r.Reset) { saveLast(r.Last); return; }
            var events = r.Events ?? [];
            if (events.Count == 0) return;
            onNotes(new(events.Select(Note.From).Select(Quiet).ToList()));
            saveLast(events[^1].Id);   // после записи в историю: оборвётся здесь — повтор она отсеет по номеру
            if (!r.More) return;
        }
    }

    /// <summary>Первое подключение: последние сообщения чата — в историю, без уведомлений.</summary>
    private async Task History(CancellationToken ct)
    {
        var last = (await api.Events(null, ct: ct).ConfigureAwait(false)).Last;
        var got = new List<Note>();
        for (long after = 0; after < last;)
        {
            var r = await api.Events(after, ct: ct).ConfigureAwait(false);
            if (r.Events is not { Count: > 0 } events) break;
            got.AddRange(events.Select(Note.From));
            after = events[^1].Id;
            last = Math.Max(last, after);
            if (!r.More) break;
        }
        if (got.Count > 0) onNotes(new(got, History: true));
        saveLast(last);
    }

    /// <summary>Тревога трёхчасовой давности не должна греметь, когда ПК включили. Если опрос не прерывался, сообщение
    /// свежее, что бы ни показывали часы ПК.</summary>
    private Note Quiet(Note n)
    {
        var steady = _okTick is { } t && Environment.TickCount64 - t < Late.TotalMilliseconds;
        return steady || DateTimeOffset.UtcNow.ToUnixTimeSeconds() - n.Ts < Late.TotalSeconds ? n : n with { Silent = true };
    }
}
