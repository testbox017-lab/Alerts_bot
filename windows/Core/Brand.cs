namespace BotApp.Core;

/// <summary>Своё у приложения «Тревоги»: имена, бот, виды сообщений. Всё, что в папках Shared, одинаково во всех
/// приложениях ботов и берёт отличия отсюда.</summary>
public static class Brand
{
    public const string Title = "Тревоги";

    /// <summary>Имя .exe (AssemblyName в App.csproj).</summary>
    public const string Exe = "Alerts";

    /// <summary>packId установщика. После первого выпуска не менять: иначе встанет вторая копия.</summary>
    public const string PackId = "Lab.Alerts";

    /// <summary>Папка настроек в %APPDATA%, имя автозапуска и единственного экземпляра.</summary>
    public const string DataName = "LabAlerts";

    /// <summary>Протокол приложения: нажатие на уведомление открывает его экран.</summary>
    public const string Scheme = "alertspc";

    public const string Repo = "https://github.com/testbox017-lab/alerts_bot";

    /// <summary>Схема ссылки подключения из бота: alertsvitlo://link?t=…</summary>
    public const string LinkScheme = "alertsvitlo";

    /// <summary>Команда боту, которая даёт ссылку, и что она разрешает.</summary>
    public const string AddCommand = "/app add ПК";
    public const string AddNote = "Чтобы менять с ПК настройки чата (области, очереди, напоминания), отправьте потом /app full ПК. " +
                                  "В группе команду отправляет её администратор: ПК покажет настройки этой группы.";

    /// <summary>В ссылке есть и адрес Tailscale, а не только Funnel.</summary>
    public static readonly bool HasTailscale = true;

    /// <summary>У бота два уровня доступа: только просмотр (/app add) и изменения (/app full).</summary>
    public static readonly bool HasLevels = true;

    /// <summary>Сколько секунд /events ждёт новое сообщение; 0 — спрашивать раз в 30 с. Тревога не должна опаздывать.</summary>
    public static readonly int LongPoll = 25;

    /// <summary>Добавка ко всем запросам (язык ответов), например "lang=ru".</summary>
    public static readonly string Query = "";

    public static readonly Cat[] Cats =
    [
        new("alert", "🚨", "Тревоги", Alarm: true),
        new("clear", "✅", "Отбои", Clears: true),
        new("power", "🔌", "Свет: скоро отключение или включение"),
        new("schedule", "📋", "Свет: изменился график"),
        new("report", "📊", "Сводки"),
        new("action", "📱", "Изменения из приложений"),
    ];

    public const string AlarmNote = "Это начало тревоги. Когда придёт отбой, он встанет на место своей тревоги.";
}
