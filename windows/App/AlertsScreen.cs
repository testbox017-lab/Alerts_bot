using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Тревоги сейчас по областям чата и статистика.</summary>
public class AlertsScreen : UserControl
{
    // «идёт 45 мин»: бот отвечает тем же, и экран не перерисовывается, а время идёт
    private readonly List<(TextBlock Label, DateTimeOffset From)> _since = [];
    private int _days = 1;

    public AlertsScreen(BotApi api) => Content = new Loader<AlertsPage>(api,
        async (a, ct) => new(await a.Alerts(ct), await a.Stats(1, ct), await a.Stats(7, ct)), Render) { Same = Tick };

    private UIElement Render(AlertsPage p)
    {
        _since.Clear();
        var stats = new ContentControl { Focusable = false };
        void Show(int days) => stats.Content = Ui.BotText(((_days = days) == 7 ? p.Week : p.Day).Text);
        Show(_days);
        return Ui.Narrow(Ui.Column(12, Now(p.Now),
            Ui.Card(Ui.Column(8, Ui.Title("Статистика"), Ui.Chips([(1, "За сутки"), (7, "7 дней")], _days, Show), stats))));
    }

    private UIElement Now(AlertsResp r)
    {
        if (r.Items is not { Count: > 0 } items || r.Error != null) return Ui.Card(Ui.BotText(r.Text));
        var col = new StackPanel();
        foreach (var g in items.GroupBy(i => i.OblastName ?? ""))
        {
            var rows = g.Select(i =>
            {
                var left = Ui.Text(i.Line);
                if (!DateTimeOffset.TryParse(i.StartedAt, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var from)) return (UIElement)left;
                var t = Ui.Small("");
                _since.Add((t, from));
                return Ui.Column(2, left, t);
            }).ToArray();
            var card = Ui.Card(Ui.Column(8, [g.Key == "" ? null : Ui.Title(g.Key), .. rows]), "SystemFillColorCriticalBackgroundBrush");
            card.Margin = new Thickness(0, col.Children.Count == 0 ? 0 : 10, 0, 0);
            col.Children.Add(card);
        }
        Tick();
        if (r.Source != null) col.Children.Add(new ContentControl { Content = Ui.Small("Источник: " + r.Source), Margin = new Thickness(0, 8, 0, 0), Focusable = false });
        return col;
    }

    private void Tick()
    {
        var now = DateTimeOffset.Now;
        foreach (var (label, from) in _since)
            Ui.Set(label, $"идёт {Schedule.Span((long)(now - from).TotalMinutes)}, с {Fmt.Time(from)}");
    }
}
