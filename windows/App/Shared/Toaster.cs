using BotApp.Core;
using Windows.Data.Xml.Dom;
using Windows.UI.Notifications;

namespace BotApp.Win;

/// <summary>Уведомления Windows. Одна группа на все: повтор с той же меткой заменяет прежнее, поэтому «✅»
/// встаёт на место своей тревоги, хотя вид у них разный.</summary>
public static class Toaster
{
    private const string Group = "bot";
    private const string SummaryTag = "summary";

    public static void Show(string xml, string tag)
    {
        var doc = new XmlDocument();
        doc.LoadXml(xml);
        ToastNotificationManager.CreateToastNotifier(AppInfo.Aumid).Show(new ToastNotification(doc) { Tag = tag, Group = Group });
    }

    public static void Show(ToastPlan plan, Func<Note, ToastLook>? look = null)
    {
        foreach (var tag in plan.Remove)
        {
            try { Remove(tag); }
            catch (Exception e) { Log.Write("Уведомление не убрано: " + e.Message); }   // новым это не мешает
        }
        foreach (var n in plan.Show) Show(ToastXml.Build(n, look?.Invoke(n)), n.Tag);
        if (plan.Summary != null) Show(ToastXml.Summary(plan.Summary, plan.Silent), SummaryTag);
    }

    public static void Remove(string tag) => ToastNotificationManager.History.Remove(tag, Group, AppInfo.Aumid);

    public static void Clear() => ToastNotificationManager.History.Clear(AppInfo.Aumid);

    public static int Count(string tag) =>
        ToastNotificationManager.History.GetHistory(AppInfo.Aumid).Count(t => t.Tag == tag && t.Group == Group);

    /// <summary>Почему уведомления не видны, или null — Windows их разрешает.</summary>
    public static string? Blocked()
    {
        try
        {
            return ToastNotificationManager.CreateToastNotifier(AppInfo.Aumid).Setting switch
            {
                NotificationSetting.Enabled => null,
                NotificationSetting.DisabledForApplication => $"выключены для приложения «{AppInfo.Title}» в параметрах Windows",
                NotificationSetting.DisabledForUser => "выключены в параметрах Windows для всех приложений",
                _ => "запрещены настройками этого ПК",
            };
        }
        catch (Exception e)
        {
            Log.Write("Состояние уведомлений: " + e.Message);
            return null;   // до первого уведомления Windows может ещё не знать приложение
        }
    }
}
