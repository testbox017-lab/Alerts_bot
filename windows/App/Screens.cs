using System.Windows;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Разделы «Тревог». MainWindow сам добавляет «Сообщения» и «Настройки».</summary>
public static class Screens
{
    public static readonly Section[] Sections =
    [
        new("alerts", "🚨 Тревоги", Live: true),
        new("power", "💡 Свет", Live: true),
        new("map", "🗺 Карта"),
        new("chat", "🛠 Настройки чата"),
    ];

    /// <param name="arg">Что открыть внутри раздела; здесь не нужно.</param>
    public static UIElement Open(string section, Shell shell, BotApi api, string arg) => section switch
    {
        "power" => new PowerPage(shell, api),
        "map" => new MapPage(api),
        "chat" => new ChatPage(shell, api),
        _ => new AlertsScreen(api),
    };

    /// <summary>Куда ведёт сообщение бота.</summary>
    public static (string Section, string Arg) For(Note n) => n.Cat switch
    {
        "alert" or "clear" => ("alerts", ""),
        "power" or "schedule" => ("power", ""),
        _ => ("notes", ""),
    };

    /// <summary>Для значка в трее: что идёт прямо сейчас, или null.</summary>
    public static async Task<string?> Alarm(BotApi api) =>
        (await api.Alerts()).Items is { Count: > 0 } items ? $"тревог: {items.Count}" : null;
}
