using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>«Сообщения»: всё, что бот присылал сам, по дням и видам; как в чате: новые внизу, старые — листать вверх.</summary>
public class NotesPage : UserControl, IPage, ILive
{
    private readonly NoteStore _store;
    private readonly Action<Note> _open;
    private readonly ScrollViewer _scroll = new() { VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false };
    private readonly ContentControl _head = new() { Focusable = false };
    private string _cat = "";
    private bool _end = true;   // читают последние: новое тоже показать
    private (long, double, int, DateTime)? _shown;

    public NotesPage(NoteStore store, Action<Note> open)
    {
        (_store, _open) = (store, open);
        Focusable = false;
        DockPanel.SetDock(_head, Dock.Top);
        Content = new DockPanel { Children = { _head, _scroll } };
        _scroll.ScrollChanged += (_, e) =>
        {
            if (_end && (e.ExtentHeightChange != 0 || e.ViewportHeightChange != 0)) _scroll.ScrollToEnd();
            else _end = _scroll.VerticalOffset >= _scroll.ScrollableHeight - 1;
        };
        Reload();
    }

    /// <summary>Раз в минуту: перерисовать, только если пришло новое, и с того же места.</summary>
    public void Auto()
    {
        if (_shown != State(_store.All)) Reload();
    }

    private static (long, double, int, DateTime) State(List<Note> all) =>
        (all.Count == 0 ? 0 : all[0].Id, all.Count == 0 ? 0 : all[0].Ts, all.Count, DateTime.Today);

    public void Reload()
    {
        var all = _store.All;
        _shown = State(all);
        var cats = Brand.Cats.Select(c => (c.Id, $"{c.Icon} {c.Label} {all.Count(n => n.Cat == c.Id)}")).Where(c => all.Any(n => n.Cat == c.Id));
        var shown = all.Where(n => _cat == "" || n.Cat == _cat).ToList();
        var place = Reading();
        _head.Content = all.Count == 0 ? null : Ui.Chips([("", $"Все {all.Count}"), .. cats], _cat, c => { _cat = c; _end = true; Reload(); });
        _head.Margin = new Thickness(0, 0, 18, all.Count == 0 ? 0 : 10);
        var items = new List<UIElement?>();
        if (all.Count > 0) items.Add(Ui.Button("🗑 Очистить историю", Clear));
        if (shown.Count == 0) items.Add(Ui.Text(all.Count == 0 ? "Пока ничего не пришло. Здесь будут сообщения бота, по видам." : "Таких сообщений нет."));
        foreach (var day in shown.OrderBy(n => n.Ts).ThenBy(n => n.Id).GroupBy(n => Fmt.At(n.Ts).Date))
        {
            items.Add(Ui.Text(day.Key.ToString("d MMMM, dddd", new System.Globalization.CultureInfo("ru")), bold: true));
            items.AddRange(day.Select(Card));
        }
        var body = Ui.Column(8, [.. items]);
        body.Margin = new Thickness(0, 0, 18, 20);
        _scroll.Content = body;   // прокрутка — та же
        if (_end) _scroll.ScrollToEnd();
        else if (place is var (key, top))
        {
            // история полна — самые старые сверху ушли: вернуть то, что читали, на прежнее место
            _scroll.UpdateLayout();
            if (Cards().FirstOrDefault(c => key.Equals(c.Tag)) is { } card) _scroll.ScrollToVerticalOffset(_scroll.VerticalOffset + Top(card) - top);
        }
    }

    private Button Card(Note n)
    {
        var card = Ui.CardButton(NoteText(n, 3), n.Head, () => _open(n));
        card.Tag = (n.Id, n.Ts);
        return card;
    }

    private IEnumerable<Button> Cards() => (_scroll.Content as Panel)?.Children.OfType<Button>().Where(b => b.Tag != null) ?? [];

    private double Top(Button card) => card.TranslatePoint(default, _scroll).Y;

    /// <summary>Верхнее сообщение на экране и где оно; null — экран не виден, места ещё нет.</summary>
    private (object Key, double Top)? Reading() =>
        _scroll.IsVisible && Cards().FirstOrDefault(c => Top(c) + c.ActualHeight > 0) is { } card ? (card.Tag, Top(card)) : null;

    private void Clear()
    {
        if (MessageBox.Show("Удалить с этого ПК всю историю сообщений? В Telegram она останется.", AppInfo.Title,
            MessageBoxButton.OKCancel, MessageBoxImage.Question) != MessageBoxResult.OK) return;
        _cat = "";
        _store.Clear();
        Reload();
    }

    public static StackPanel NoteText(Note n, int lines)
    {
        var text = n.Text == "" ? null : Ui.Text(n.Text, 13);
        if (text != null)
        {
            text.MaxHeight = lines * 18;
            text.TextTrimming = TextTrimming.CharacterEllipsis;
        }
        return Ui.Column(2, Ui.Small(string.Join(" · ", new[] { n.Category.Icon + " " + n.Category.Label, Fmt.Time(n.Ts) })),
            Ui.Text(n.Head, bold: true), text);
    }
}
