using System.Xml.Linq;
using BotApp.Core;
using Xunit;

namespace BotApp.Tests;

// Проверки общей части: файл одинаков во всех приложениях ботов. Проверки своего — рядом, в папке Tests.

public class ConnectTests
{
    private const string F = "f=https%3A%2F%2Fsrv.tailnet.ts.net%3A8443", U = "u=http%3A%2F%2F100.64.0.1%3A8081", T = "t=abcdefghij_-1";
    private static string Link(params string[] q) => Brand.LinkScheme + "://link?" + string.Join('&', q);

    [Fact]
    public void TakesFunnelOrTailscaleAddress()
    {
        Assert.Equal(new Connection("https://srv.tailnet.ts.net:8443", "abcdefghij_-1"), ConnectLink.Parse(Link(U, F, T), false, out _));
        Assert.Equal(new Connection("http://100.64.0.1:8081", "abcdefghij_-1"), ConnectLink.Parse(Link(T, U, F), true, out _));
        Assert.Equal("https://srv.ts.net/bot", ConnectLink.Parse(Link(T, "f=https%3A%2F%2Fsrv.ts.net%2Fbot%2F"), false, out _)!.Url);
    }

    [Fact]
    public void FindsLinkInsideMessage() =>
        Assert.NotNull(ConnectLink.Parse("📱 Отсканируйте QR\n" + Link(U, F, T).Replace("&", "&amp;") + "\nСообщение удалится", false, out _));

    [Fact]
    public void Rejects()
    {
        foreach (var text in new[] { null, "просто текст", Link(U, T), Link(T, "f=http%3A%2F%2Fsrv.ts.net"), Link(F, "t=a%20b"),
                     Link(T, "f=https%3A%2F%2Fuser%40evil.example"), Link(U, F, T).Replace("://", "x://") })
        {
            Assert.Null(ConnectLink.Parse(text, false, out var error));
            Assert.NotEqual("", error);
        }
    }

    [Fact]
    public void TokenIsNotPrinted() => Assert.DoesNotContain("secret", new Connection("https://x", "token_secret").ToString());

    [Fact]
    public async Task ExchangesQrToken()
    {
        using var bot = new FakeBot();
        bot.Answer = p => p switch
        {
            "POST /link" when bot.LastAuth == "Bearer token_from_qr" => (200, """{"token":"token_permanent_1"}"""),
            "GET /me" when bot.LastAuth == "Bearer token_permanent_1" => (200, """{"device":"ПК","level":"full"}"""),
            _ => (404, "{}"),
        };
        var (c, me) = await ConnectLink.ConnectAsync(new Connection(bot.Url, "token_from_qr"));
        Assert.Equal(("token_permanent_1", "ПК", true), (c.Token, me.Device, me.CanEdit));
    }
}

public class ApiTests
{
    [Fact]
    public async Task ReadsSnakeCaseAndIgnoresUnknown()
    {
        using var bot = new FakeBot { Answer = _ => (200, """{"device":"ПК","level":"read","new_field":1}""") };
        Assert.Equal(new Me("ПК", "read"), await bot.Api().Me());
        Assert.True(new Me("ПК").CanEdit);   // у бота без уровней менять можно всегда
        Assert.False(new Me("ПК", "read").CanEdit);
    }

    [Fact]
    public async Task DeniedOnlyByBotItself()
    {
        var denied = 0;
        using var bot = new FakeBot { Answer = _ => (401, "<html>proxy</html>") };
        var api = bot.Api(denied: () => denied++);
        Assert.Equal(401, (await Assert.ThrowsAsync<ApiError>(() => api.Me())).Code);
        Assert.Equal(0, denied);
        bot.Answer = _ => (401, """{"error":"unauthorized"}""");
        await Assert.ThrowsAsync<ApiError>(() => api.Me());
        Assert.Equal(1, denied);
    }

    [Fact]
    public async Task RedirectIsNotFollowed()   // токен не должен уйти на другой адрес
    {
        using var other = new FakeBot { Answer = _ => (200, "{}") };
        using var bot = new FakeBot { Answer = _ => (302, other.Url + "/x") };
        await Assert.ThrowsAsync<ApiError>(() => bot.Api().Me());
        Assert.Empty(other.Requests);
    }

    [Fact]
    public async Task NoLinkIsCodeZero()
    {
        var bot = new FakeBot();
        var api = bot.Api();
        bot.Dispose();
        Assert.Equal(0, (await Assert.ThrowsAsync<ApiError>(() => api.Me())).Code);
    }

    [Fact]
    public void OfflineIsPerTokenAndWipes()
    {
        using var dir = new TempDir();
        var o = new Offline(dir.File("o"), "a");
        Assert.Throws<NotSaved>(() => o.Get("/x"));
        o.Put("/x", [1, 2]);
        Assert.Equal([1, 2], o.Get("/x").Body);
        Assert.Throws<NotSaved>(() => new Offline(dir.File("o"), "другой токен").Get("/x"));
        Offline.Wipe(dir.File("o"));
        Assert.Throws<NotSaved>(() => o.Get("/x"));
        o.Put("/x", [1]);   // ответ после выхода на диск не попадает
        Assert.False(Directory.Exists(dir.File("o")));
    }
}

public class HtmlTests
{
    [Fact]
    public void StylesNestAndEntitiesDecode() => Assert.Equal(
        [new Span("a ", TextStyle.Bold), new Span("b", TextStyle.Bold | TextStyle.Italic), new Span(" <&> \n"), new Span("x  y", TextStyle.Code)],
        TgHtml.Parse("<b>a <i>b</i></b> &lt;&amp;&gt; \n<pre>x  y</pre>"));

    [Fact]
    public void OnlyHttpsLinks() => Assert.Equal([new Span("ok", Url: "https://a.b/?x=1&y=2"), new Span(" bad")],
        TgHtml.Parse("<a href=\"https://a.b/?x=1&amp;y=2\">ok</a> <a href=\"file:///c:/x.exe\">bad</a>"));

    [Fact]
    public void BrokenHtmlStaysReadable() => Assert.Equal("a < b и c", TgHtml.Plain("a < b</i> <b>и c"));
}

public class NoteTests
{
    private static readonly string Alarm = Brand.Cats.First(c => c.Alarm).Id, Other = Brand.Cats.First(c => !c.Alarm && !c.Clears).Id;

    private static Note N(long id, string? cat = null, string key = "", bool silent = false) =>
        new(id, 1000 + id, cat ?? Alarm, "h" + id, Key: key, Silent: silent);

    [Fact]
    public void UnknownKindIsAlarm() => Assert.True(Cat.Of("новый вид").Alarm);   // лучше лишнее уведомление, чем пропущенное

    [Fact]
    public void LastOfOneKeyIsShown()
    {
        Assert.True(N(1, key: new string('я', 500)).Tag.Length <= 64);
        Assert.Equal([2, 3], ToastPlan.For([N(1, key: "k"), N(2, key: "k"), N(3)], new HashSet<string>(), false).Show.Select(n => n.Id));
    }

    [Fact]
    public void ManyBecomeOne()
    {
        var p = ToastPlan.For([N(1), N(2), N(3), N(4, Other)], new HashSet<string>(), false);
        Assert.Empty(p.Show);
        Assert.Equal("4 новых сообщения, тревог: 3", p.Summary);
        Assert.Null(ToastPlan.For([N(1), N(2), N(3), N(4, Other)], new HashSet<string> { Other }, false).Summary);
        Assert.Empty(ToastPlan.For([N(1)], new HashSet<string>(), true).Show);   // пауза
    }

    [Fact]
    public void XmlIsSafeAndClickable()
    {
        var n = N(7) with { Head = "Диск </text> & \u0001", Text = new string('я', 399) + "😀😀", Silent = true };
        var x = XElement.Parse(ToastXml.Build(n, new(true, "IM")));
        Assert.Equal("Диск </text> & ", x.Descendants("text").First().Value);
        Assert.Equal(Brand.Scheme + "://open?id=7", x.Attribute("launch")!.Value);
        Assert.Equal("true", x.Element("audio")!.Attribute("silent")!.Value);
        Assert.Null(x.Attribute("scenario"));   // пришло без звука — и висеть не должно
    }

    [Fact]
    public void OnlyAlarmStays()
    {
        var x = XElement.Parse(ToastXml.Build(N(1), new(true, "IM")));
        Assert.Equal("reminder", x.Attribute("scenario")!.Value);
        Assert.Equal("ms-winsoundevent:Notification.IM", x.Element("audio")!.Attribute("src")!.Value);
        Assert.Equal("dismiss", x.Descendants("action").Single().Attribute("arguments")!.Value);
        Assert.Null(XElement.Parse(ToastXml.Build(N(1, Other), new(true))).Attribute("scenario"));
        Assert.Null(XElement.Parse(ToastXml.Build(N(1))).Attribute("scenario"));
    }

    [Fact]
    public void LongSoundNeedsLongToast()
    {
        var x = XElement.Parse(ToastXml.Build(N(1), new(false, "Looping.Alarm")));
        Assert.Equal(("long", "true"), (x.Attribute("duration")!.Value, x.Element("audio")!.Attribute("loop")!.Value));
    }

    [Fact]
    public void OpensOnlyOwnLinks()   // ссылку приложения может открыть любая страница
    {
        Assert.Equal((7L, null), ToastXml.ParseOpen(ToastXml.OpenUri(7)));
        Assert.Equal((null, "notes"), ToastXml.ParseOpen(Brand.Scheme + "://open/?screen=notes"));
        foreach (var bad in new[] { Brand.Scheme + "://delete?id=7", "https://open?id=7", "--tray", null })
            Assert.Null(ToastXml.ParseOpen(bad));
    }

    [Fact]
    public void HistorySurvivesRestartWithoutDuplicates()
    {
        using var dir = new TempDir();
        var s = new NoteStore(dir.File("notes.json"));
        Assert.Equal(2, s.Add([N(1), N(2)]).Count);
        Assert.Equal([3], s.Add([N(2), N(3)]).Select(n => n.Id));
        Assert.Equal([3, 2, 1], new NoteStore(dir.File("notes.json")).All.Select(n => n.Id));
        File.WriteAllText(dir.File("notes.json"), "{битый");
        Assert.Empty(new NoteStore(dir.File("notes.json")).All);
        Assert.Equal("{битый", File.ReadAllText(dir.File("notes.json.bad")));
    }

    [Fact]
    public void BusyFileIsNotTakenForEmpty()   // антивирус держит файл: история не должна стереться
    {
        using var dir = new TempDir();
        new NoteStore(dir.File("notes.json")).Add([N(1)]);
        var hold = new FileStream(dir.File("notes.json"), FileMode.Open, FileAccess.ReadWrite, FileShare.None);
        // отдельный поток, а не Task.Delay: общий пул при нагрузке отпустил бы файл слишком поздно
        new Thread(() => { Thread.Sleep(300); hold.Dispose(); }).Start();
        Assert.Single(new NoteStore(dir.File("notes.json")).All);
    }
}

public class FeedTests
{
    private long? _last;
    private readonly List<Batch> _got = [];

    private Feed Make(FakeBot bot, int longPoll = 0) => new(bot.Api(), () => _last, v => _last = v, _got.Add, longPoll);

    private static string Events(long last, bool more, params (long Id, double Ts)[] events) =>
        System.Text.Encoding.UTF8.GetString(Json.Write(new EventsResp(events.Select(e => new BotEvent(e.Id, e.Ts, Head: "h" + e.Id)).ToList(), last, more)));

    private static double Now => DateTimeOffset.UtcNow.ToUnixTimeSeconds();

    [Fact]
    public async Task FirstTimeFillsHistoryThenOnlyNew()
    {
        using var bot = new FakeBot();
        var feed = Make(bot);
        bot.Answer = p => p switch
        {
            "GET /events" => (200, Events(41, false)),
            "GET /events?after=0" => (200, Events(41, true, (39, 1), (40, 2))),
            "GET /events?after=40" => (200, Events(41, false, (41, 3))),
            _ => (500, "{}"),
        };
        await feed.Step();
        Assert.Equal((41L, FeedState.Ok), (_last!.Value, feed.State));
        var h = Assert.Single(_got);
        Assert.True(h.History);
        Assert.Equal([39, 40, 41], h.Notes.Select(n => n.Id));
        bot.Answer = p => p == "GET /events?after=41" ? (200, Events(43, true, (42, Now))) : (200, Events(43, false, (43, Now)));
        await feed.Step();
        Assert.Equal([(42L, false), (43L, false)], _got.Skip(1).Select(b => (b.Notes.Single().Id, b.History)));
        Assert.Equal(43, _last);
    }

    [Fact]
    public async Task EmptyChatHasNoHistory()
    {
        using var bot = new FakeBot { Answer = _ => (200, """{"events":[],"last":0}""") };
        await Make(bot).Step();
        Assert.Equal(0, _last);
        Assert.Empty(_got);
    }

    [Fact]
    public async Task ResetStartsFromNewNumber()
    {
        _last = 900;
        using var bot = new FakeBot { Answer = _ => (200, """{"events":[],"last":3,"more":false,"reset":true}""") };
        await Make(bot).Step();
        Assert.Equal(3, _last);
    }

    [Fact]
    public async Task LateNewsAreSilentAfterGap()   // ПК спал: тревога трёхчасовой давности не должна греметь
    {
        _last = 1;
        using var bot = new FakeBot { Answer = _ => (200, Events(3, false, (2, Now - 3 * 3600), (3, Now - 5))) };
        var feed = Make(bot);
        await feed.Step();
        Assert.Equal([true, false], _got.Single().Notes.Select(n => n.Silent));
        bot.Answer = _ => (200, Events(4, false, (4, Now - 3 * 3600)));   // связь не прерывалась — часы ПК отстают
        await feed.Step();
        Assert.False(_got[1].Notes.Single().Silent);
    }

    [Fact]
    public async Task LongPollWaitsOnlyWhenLinkIsKnown()
    {
        _last = 1;
        using var bot = new FakeBot { Answer = _ => (200, Events(1, false)) };
        var feed = Make(bot, longPoll: 25);
        await feed.Step();
        await feed.Step();
        Assert.Equal(["GET /events?after=1", "GET /events?after=1&wait=25"], bot.Requests);
        Assert.Equal(1, feed.Pause.TotalSeconds);
        bot.Answer = _ => (500, "{}");
        await feed.Step();
        Assert.Equal(5, feed.Pause.TotalSeconds);
    }

    [Fact]
    public async Task WakeBreaksWaiting()
    {
        _last = 1;
        using var hold = new ManualResetEventSlim();
        using var bot = new FakeBot();
        bot.Answer = p => { if (p.Contains("wait")) hold.Wait(5000); return (200, Events(1, false)); };
        var feed = Make(bot, longPoll: 25);
        await feed.Step();
        var step = feed.Step();
        while (!bot.Requests.ToArray().Any(r => r.Contains("wait"))) await Task.Delay(20);
        feed.Wake();
        await step.WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal(FeedState.Ok, feed.State);
        hold.Set();
    }

    [Fact]
    public async Task OldBotIsNamed()
    {
        _last = 1;
        using var bot = new FakeBot { Answer = _ => (404, "404: Not Found") };
        var feed = Make(bot);
        await feed.Step();
        Assert.Equal(FeedState.OldBot, feed.State);
        bot.Answer = _ => (404, """{"error":"chat_not_set_up"}""");
        await feed.Step();
        Assert.Equal(FeedState.NoLink, feed.State);
    }

    [Fact]
    public async Task SlowsDownWithoutLinkAndStopsWhenDenied()
    {
        using var bot = new FakeBot { Answer = _ => (500, "{}") };
        var feed = Make(bot);
        Assert.Equal(30, feed.Pause.TotalSeconds);
        var pauses = new List<double>();
        for (var i = 0; i < 4; i++) { await feed.Step(); pauses.Add(feed.Pause.TotalMinutes); }
        Assert.Equal([1, 2, 5, 5], pauses);
        Assert.Equal(FeedState.NoLink, feed.State);
        bot.Answer = _ => (401, """{"error":"unauthorized"}""");
        feed.Wake();
        await feed.Run(CancellationToken.None).WaitAsync(TimeSpan.FromSeconds(10));
        Assert.Equal(FeedState.Denied, feed.State);
    }

    [Fact]
    public async Task ProxyPageDoesNotStopFeed()   // 401 от страницы входа в Wi-Fi: токен ещё годен
    {
        using var bot = new FakeBot { Answer = _ => (401, "<html>login</html>") };
        var feed = Make(bot);
        await feed.Step();
        Assert.Equal(FeedState.NoLink, feed.State);
        Assert.DoesNotContain("токен", feed.Error);
    }
}

public class FmtTests
{
    [Fact]
    public void Texts()
    {
        Assert.Equal("1.5 КБ", Fmt.Bytes(1536));
        Assert.Equal(["1 я", "2 ю", "5 й", "11 й", "21 я", "112 й"], new[] { 1, 2, 5, 11, 21, 112 }.Select(n => $"{n} {Fmt.Plural(n, "я", "ю", "й")}"));
    }
}
