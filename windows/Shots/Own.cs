using System.IO;
using System.Windows;
using System.Windows.Controls;
using BotApp.Core;
using BotApp.Tests;
using BotApp.Win;
using static BotApp.Shots.Harness;

namespace BotApp.Shots;

/// <summary>Выдуманные данные «Тревог» и проверки их экранов.</summary>
internal static class Own
{
    private static readonly double Now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
    private static readonly DateOnly Today = Schedule.DayOf(DateTimeOffset.Now);
    private static bool _editing;

    static Own() => PowerPage.Clock = () =>   // 16:30 по Киеву, когда бы ни шла проверка
    {
        var t = Today.ToDateTime(new TimeOnly(16, 30));
        return new(t, TimeZoneInfo.FindSystemTimeZoneById("Europe/Kyiv").GetUtcOffset(t));
    };

    public static readonly List<BotEvent> Notes =
    [
        new(1, Now - 90000, false, "🌅 Утренняя сводка", "🚨 За сутки: 3 тревоги, 4 ч 10 мин\n💡 Черга 1.1: 08:00–10:00, 18:00–21:00", "report"),
        new(2, Now - 9000, true, "📋 График обновлён", "Черниговоблэнерго, очередь 1.1\nСегодня: 18:00–21:00", "schedule"),
        new(3, Now - 7200, false, "🚨 Воздушная тревога: 🟡 Ніжинський район", "Черниговская область\nИсточник: alerts.in.ua", "alert", Key: "ч|н|air"),
        new(4, Now - 4500, false, "✅ Отбой: Ніжинський район", "Тревога длилась 45 мин, №2 за сутки", "clear", Key: "ч|н|air"),
        new(5, Now - 60, false, "🚨 Воздушная тревога: 🔴 вся область", "Черниговская область\nИсточник: alerts.in.ua", "alert", Key: "ч|ч|air"),
    ];

    private static byte[] File(string name) => System.IO.File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "pics", name));

    public static byte[]? Image(string request) =>
        request.StartsWith("GET /map24.png") ? File("map24.png") : request.StartsWith("GET /map.png") ? File("map.png") : request.StartsWith("GET /map.gif") ? File("map.gif") : null;

    private static QueueDto Queue(string src, string oblast, string name, string queue, string[][] today, string[][]? tomorrow, bool main = false, bool reference = false) =>
        new(src, oblast, name, queue, new[] { (Today, today), (Today.AddDays(1), tomorrow) }.Where(d => d.Item2 != null)
            .ToDictionary(d => Schedule.Iso(d.Item1), d => d.Item2!.Select(c => c.ToList()).ToList()), main && _editing ? [Schedule.Iso(Today)] : [], main, reference);

    private const string Text = "<b>💡 Черниговоблэнерго, очередь 1.1</b>\nСегодня: 🔴 02:00–05:00, 18:00–21:00\nЗавтра: графика ещё нет\n\n<i>Обновлено в 16:20</i>";

    public static object? Answer(string request, string path) => path switch
    {
        "/alerts" => new AlertsResp([
            new("a", "Черниговская область", "Чернігівська область", "вся область", "Воздушная тревога", "whole", DateTimeOffset.UtcNow.AddMinutes(-1).ToString("o")),
            new("b", "Черниговская область", "Ніжинський район", "Ніжинський район", "Угроза артобстрела", "part", DateTimeOffset.UtcNow.AddMinutes(-95).ToString("o")),
            new("c", "Харьковская область", "Харківська область", "вся область", "Воздушная тревога", "whole", DateTimeOffset.UtcNow.AddDays(-2).ToString("o"))],
            "текст", "alerts.in.ua"),
        "/stats" => new Stats(1, request.Contains("days=7") ? "<b>📊 За 7 дней</b>\nЧерниговская область: 21 тревога, 19 ч 40 мин\nБез света (1.1): 34 ч" : "<b>📊 За сутки</b>\nЧерниговская область: 3 тревоги, 4 ч 10 мин\nХарьковская область: 1 тревога, 24 ч"),
        "/power" or "/svet" => new PowerResp([
            Queue("chernihiv", "Черниговская область", "Черниговоблэнерго", "1.1", _editing ? [["18:30", "20:00"]] : [["02:00", "05:00"], ["18:00", "21:00"]], null, main: true),
            Queue("kyiv", "Киев", "ДТЭК", "3.2", [["14:00", "17:30"], ["22:00", "24:00"]], [["00:00", "02:00"], ["09:30", "13:00"]]),
            Queue("static:kherson", "Херсонская область", "Херсоноблэнерго", "2.1", [["06:00", "10:00"]], null, reference: true)], Text, Full),
        "/map24/types" => new MapTypes([new("air_raid", "Воздушная тревога"), new("artillery_shelling", "Угроза артобстрела")]),
        "/options" => new ChatOptions(
            new[] { "Винницкая", "Волынская", "Днепропетровская", "Житомирская", "Запорожская", "Киевская", "Одесская", "Полтавская", "Сумская", "Харьковская", "Херсонская", "Черниговская" }
                .Select(n => new Named(n, n + " область")).Append(new("Київ", "Киев")).ToList(),
            [new("chernihiv", "Черниговоблэнерго", "Черниговская область"), new("kyiv", "ДТЭК", "Киев"), new("odesa", "ДТЭК", "Одесская область")],
            [0, 5, 10, 15, 30, 45, 60, 90, 120], ["06:00", "07:00", "08:00", "09:00"], ["22:00-07:00", "23:00-07:00"],
            [new("air_raid", "Воздушная тревога"), new("artillery_shelling", "Угроза артобстрела"), new("urban_fights", "Уличные бои"), new("chemical", "Химическая угроза"), new("nuclear", "Радиационная угроза")]),
        "/settings" => new ChatSettings(["Черниговская", "Харьковская"], new() { ["Черниговская"] = [["Ніжинський район", ""], ["Чернігівський район", "Чернігівська територіальна громада"]] },
            ["Ніжин"], new() { ["chernihiv"] = ["1.1", "3.2"], ["kyiv"] = ["10.1"] }, 15, 0, "07:00", null, ["chemical"],
            "⚙️ <b>Настройки</b>\n📍 Черниговская область: Ніжинський район\n💡 Черниговоблэнерго: 1.1\n⏰ Напоминание за 15 мин"),
        "/queues" => new QueuesResp(Enumerable.Range(1, 12).Select(i => $"{(i + 1) / 2}.{2 - i % 2}").Append("10.1").ToList()),
        "/raions" => new RaionsResp([new("Корюківський район", [new("Корюківська територіальна громада", "Корюківська"), new("Менська територіальна громада", "Менська")]),
            new("Ніжинський район", [new("Бахмацька територіальна громада", "Бахмацька")]),
            new("Чернігівський район", [new("Чернігівська територіальна громада", "Чернігівська"), new("Любецька територіальна громада", "Любецька"), new("Остерська територіальна громада", "Остерська")])]),
        _ => null,
    };

    public static void Light(Shell shell, FakeBot bot, MainWindow w)
    {
        w.Go("alerts");
        Wait(w);
        if (!Shows(w, "идёт 1 ч 35 мин, с ")) Failed.Add("Нет времени тревоги");
        Click(w, "7 дней");
        Shot(w, "alerts-week");

        w.Go("power");
        Wait(w);
        if (!Shows(w, "До отключения 1 ч 30 мин, в 18:00")) Failed.Add("Нет времени до отключения");
        Modal(w, "✏️ Исправить график",
            d => { Shot(d, "svet", wait: false); Click(d, "Убрать отрезок"); Click(d, "➕ Добавить отрезок"); },
            d => { Shot(d, "svet-edit", wait: false); Click(d, "Дальше"); });
        // сам вопрос: снимок и «Да» — вторым проходом, с подтверждением
        Modal(w, "✏️ Исправить график", [d => { Click(d, "Дальше"); }, .. Yes("svet-ask")]);
        Sent(bot, "POST /svet");
        _editing = true;
        w.Reload();
        ShotTall(w, "power-edited", 1300);
        Modal(w, "✏️ Исправить график", [d => { Shot(d, "svet-manual", wait: false); Click(d, "↩️ Вернуть график облэнерго"); }, .. Yes()]);
        if (bot.LastBody is not { } b || !b.Contains("\"intervals\":null")) Failed.Add("Ручная правка не снята: " + bot.LastBody);
        _editing = false;

        w.Go("map");
        Wait(w);
        Click(w, "За сутки");
        Shot(w, "map-day");
        Click(w, "Угроза артобстрела");
        Wait(w);
        Sent(bot, "GET /map24.png?type=artillery_shelling");
        Click(w, "По часам");
        for (var i = 0; i < 2; i++) Wait(w);
        Shot(w, "map-hours");
        var frames = GifView.Frames(File("map.gif"));
        if (frames.Count < 8 || Find<Slider>(w)?.Maximum != frames.Count - 1) Failed.Add("Кадров анимации: " + frames.Count);

        w.Go("chat");
        ShotTall(w, "chat-tall");
        Click(w, "Сохранить");
        if (!Shows(w, "Ничего не изменено.")) Failed.Add("Сохранение без изменений");
        Modal(w, "Районы: Черниговская область",
            d => { Shot(d, "raions", wait: false); Click(d, "Громады: Корюківський район"); },
            d => { Click(d, "Менська"); Shot(d, "raions-open", wait: false); d.Close(); });
        if (!Shows(w, "Менська громада")) Failed.Add("Выбранная громада не видна");
        Click(w, "Одесская область");
        Click(w, "09:00");
        Modal(w, "Сохранить", Yes("chat-ask"));
        Sent(bot, "POST /settings");
        if (!bot.LastBody.Contains("\"summary\":\"09:00\"") || !bot.LastBody.Contains("Менська") || bot.LastBody.Contains("power")) Failed.Add("Сохранилось не то: " + bot.LastBody);
    }

    public static void Dark(Shell shell, FakeBot bot, MainWindow w) { }

    public static void ReadOnly(Shell shell, FakeBot bot, MainWindow w)
    {
        w.Go("chat");
        Shot(w, "chat-readonly");
        if (Button(w, "Сохранить") != null) Failed.Add("Настройки можно менять без права");
        w.Go("power");
        Wait(w);
        if (Button(w, "✏️ Исправить график") != null) Failed.Add("График можно править без права");
    }
}
