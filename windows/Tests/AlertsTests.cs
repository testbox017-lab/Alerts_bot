using BotApp.Core;
using Xunit;

namespace BotApp.Tests;

public class ClearTests
{
    private static Note N(long id, string cat, string key = "") => new(id, 1000 + id, cat, "h" + id, Key: key);

    [Fact]
    public void ClearReplacesItsAlarm()
    {
        var p = ToastPlan.For([N(1, "alert", "k"), N(2, "clear", "k")], new HashSet<string>(), false);
        Assert.Equal([2], p.Show.Select(n => n.Id));
        Assert.Empty(p.Remove);
        Assert.Equal(N(1, "alert", "k").Tag, N(2, "clear", "k").Tag);
    }

    [Fact]
    public void HiddenClearStillRemovesAlarm()
    {
        var clear = N(2, "clear", "k");
        Assert.Equal([clear.Tag], ToastPlan.For([clear], new HashSet<string> { "clear" }, false).Remove);
        Assert.Equal([clear.Tag], ToastPlan.For([N(1, "alert"), clear], new HashSet<string>(), true).Remove);   // пауза
    }

    [Fact]
    public void ManyWithClearRemoveEndedAlarms()   // иначе оконченная тревога остаётся в центре уведомлений
    {
        var p = ToastPlan.For([N(1, "alert"), N(2, "alert"), N(3, "alert"), N(4, "clear", "k")], new HashSet<string>(), false);
        Assert.NotNull(p.Summary);
        Assert.Equal([N(4, "clear", "k").Tag], p.Remove);
    }
}

public class ScheduleTests
{
    private static QueueDto Q(params (string Day, string[][] Cuts)[] days) =>
        new(Queue: "1.1", Days: days.ToDictionary(d => d.Day, d => d.Cuts.Select(c => c.ToList()).ToList()));

    private static DateTimeOffset At(string kyiv) => DateTimeOffset.Parse(kyiv + "+02:00");

    [Fact]
    public void NowAndNextChange()
    {
        var q = Q(("2026-12-24", [["02:00", "05:00"], ["18:00", "24:00"]]), ("2026-12-25", [["00:00", "02:00"]]));
        Assert.Equal("🟢 Сейчас свет есть. До отключения 1 ч 30 мин, в 18:00", Schedule.Text(q, At("2026-12-24T16:30")));
        Assert.Equal("🔴 Сейчас без света. До включения 4 ч, в 25.12 02:00", Schedule.Text(q, At("2026-12-24T22:00")));   // через полночь — одним отрезком
        Assert.Equal("🟢 Сейчас свет есть, отключений дальше по графику не видно", Schedule.Text(q, At("2026-12-25T02:00")));
        Assert.Equal("Графика на сегодня ещё нет", Schedule.Text(q, At("2026-12-26T10:00")));
        Assert.StartsWith("График для справки", Schedule.Text(q with { Reference = true }, At("2026-12-24T19:00")));
    }

    [Fact]
    public void ClockChangeDay()   // 25.10.2026 в сутках 25 часов
    {
        var q = Q(("2026-10-25", [["18:00", "20:00"]]));
        Assert.Equal("🟢 Сейчас свет есть. До отключения 18 ч, в 18:00", Schedule.Text(q, DateTimeOffset.Parse("2026-10-25T01:00+03:00")));
    }

    [Fact]
    public void Cuts()
    {
        Assert.Equal([new(60, 180), new(300, 360)], Schedule.Merged([new(300, 360), new(60, 120), new(120, 180), new(90, 100)]));
        Assert.Equal(new Cut(1080, 1200), Schedule.Next([]));
        Assert.Equal(new Cut(1380, 1440), Schedule.Next([new(1200, 1380)]));
        Assert.Equal(new Cut(0, 120), Schedule.Next([new(1200, 1440)]));
        Assert.Equal("18:00–24:00", Schedule.DayText([new(1080, 1440)]));
        Assert.Equal("без отключений", Schedule.DayText([]));
        Assert.Equal("1 д 2 ч", Schedule.Span(26 * 60 + 5));
    }

    [Fact]
    public async Task SavesManualSchedule()
    {
        using var bot = new FakeBot { Answer = _ => (200, """{"queues":[],"text":"ok"}""") };
        await bot.Api().SaveSvet(new(2026, 12, 24), [new(1080, 1440)]);
        Assert.Equal("""{"day":"2026-12-24","intervals":[["18:00","24:00"]]}""", bot.LastBody);
        await bot.Api().SaveSvet(new(2026, 12, 25), null);
        Assert.Equal("""{"day":"2026-12-25","intervals":null}""", bot.LastBody);
    }
}

public class DraftTests
{
    private static ChatSettings Chat() => Json.Read<ChatSettings>("""
        {"oblasts":["Чернігівська область"],"raions":{"Чернігівська область":[["Ніжинський район",""]]},"raion_typed":["Ніжин"],
         "power":{"chernihiv":["1.1"],"kyiv":["3.2"]},"remind":15,"remind_up":0,"summary":"07:00","quiet":null,"mute":["chemical"],"text":"t"}
        """u8)!;

    private static string Body(Draft d) => System.Text.Encoding.UTF8.GetString(Json.Write(d.Changes().Body));

    [Fact]
    public void NothingChangedSendsNothing() => Assert.Empty(new Draft(Chat()).Changes().Body);

    [Fact]
    public void SendsOnlyChanged()
    {
        var d = new Draft(Chat()) { RemindUp = 30, Summary = null, Quiet = "22:00-07:00" };
        d.Mute.Clear();
        d.Typed.Clear();
        Assert.Equal("""{"remind_up":30,"summary":null,"quiet":"22:00-07:00","mute":[],"raion_typed":[]}""", Body(d));
        Assert.Equal(["напоминание о включении", "утренняя сводка", "тихие часы", "типы тревог", "районы и громады"], d.Changes().Names);
    }

    [Fact]
    public void PowerKeepsOrderAndNeedsQueue()
    {
        var d = new Draft(Chat());
        d.Power.Reverse();
        Assert.Equal("""{"power":{"kyiv":["3.2"],"chernihiv":["1.1"]}}""", Body(d));   // первая — главная
        d.Power.Add(("odesa", []));
        Assert.Equal("odesa", d.Unfinished);
    }

    [Fact]
    public void WholeRaionReplacesItsHromadas()
    {
        const string o = "Чернігівська область";
        var d = new Draft(Chat());
        d.Toggle(o, new("Ніжинський район"));
        d.Toggle(o, new("Ніжинський район", "Бахмацька територіальна громада"));
        d.Toggle(o, new("Корюківський район", "Менська територіальна громада"));
        Assert.Equal(["Бахмацька громада", "Менська громада"], d.RaionsOf(o).Select(p => p.Title));
        d.Toggle(o, new("Ніжинський район"));
        Assert.Equal(["Менська громада", "Ніжинський район"], d.RaionsOf(o).Select(p => p.Title));
    }

    [Fact]
    public void RemovedOblastSendsNoRaions()
    {
        var d = new Draft(Chat());
        d.Oblasts.Clear();
        Assert.Equal("""{"oblasts":[]}""", Body(d));
    }
}
