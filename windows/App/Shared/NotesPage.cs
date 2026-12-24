using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>«Сообщения»: всё, что бот присылал сам, по дням и видам.</summary>
public class NotesPage : UserControl, IPage, ILive
{
    private readonly NoteStore _store;
    private readonly Action<Note> _open;
    private readonly ScrollViewer _scroll = new() { VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false };
    private string _cat = "";
    private (long, double, int, DateTime)? _shown;

    public NotesPage(NoteStore store, Action<Note> open)
    {
        (_store, _open) = (store, open);
        Focusable = false;
        Content = _scroll;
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
        var items = new List<UIElement?>();
        if (all.Count > 0) items.Add(Ui.Chips([("", $"Все {all.Count}"), .. cats], _cat, c => { _cat = c; Reload(); _scroll.ScrollToTop(); }));
        if (shown.Count == 0) items.Add(Ui.Text(all.Count == 0 ? "Пока ничего не пришло. Здесь будут сообщения бота, по видам." : "Таких сообщений нет."));
        foreach (var day in shown.GroupBy(n => Fmt.At(n.Ts).Date))
        {
            items.Add(Ui.Text(day.Key.ToString("d MMMM, dddd", new System.Globalization.CultureInfo("ru")), bold: true));
            items.AddRange(day.Select(n => Ui.CardButton(NoteText(n, 3), n.Head, () => _open(n))));
        }
        if (all.Count > 0) items.Add(Ui.Button("🗑 Очистить историю", () =>
        {
            if (MessageBox.Show("Удалить с этого ПК всю историю сообщений? В Telegram она останется.", AppInfo.Title,
                MessageBoxButton.OKCancel, MessageBoxImage.Question) != MessageBoxResult.OK) return;
            _cat = "";
            _store.Clear();
            Reload();
        }));
        var body = Ui.Column(8, [.. items]);
        body.Margin = new Thickness(0, 0, 18, 20);
        _scroll.Content = body;   // прокрутка — та же, место в списке остаётся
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
