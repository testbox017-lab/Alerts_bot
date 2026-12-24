using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>«Сообщения»: всё, что бот присылал сам, по дням и видам. Новые внизу, как в Telegram и на телефоне.</summary>
public class NotesPage : UserControl, IPage, ILive
{
    private readonly NoteStore _store;
    private readonly Action<Note> _open;
    private readonly ScrollViewer _scroll = new() { VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false };
    private readonly ContentControl _cats = new() { Focusable = false, Margin = new Thickness(0, 0, 18, 8) };
    private bool _atEnd = true;   // открыт на последних: новое сообщение прокручивает список к себе
    private string _cat = "";
    private (long, double, int, DateTime)? _shown;

    public NotesPage(NoteStore store, Action<Note> open)
    {
        (_store, _open) = (store, open);
        Focusable = false;
        _scroll.ScrollChanged += Scrolled;
        DockPanel.SetDock(_cats, Dock.Top);
        var all = new DockPanel();
        all.Children.Add(_cats);
        all.Children.Add(_scroll);
        Content = all;
        Reload();
    }

    /// <summary>Прокрутил человек — запомнить, у конца ли он; изменился сам список или окно — остаться у конца.</summary>
    private void Scrolled(object sender, ScrollChangedEventArgs e)
    {
        if (e.OriginalSource != _scroll) return;
        if (e.ExtentHeightChange == 0 && e.ViewportHeightChange == 0) _atEnd = _scroll.VerticalOffset >= _scroll.ScrollableHeight - 2;
        else if (_atEnd) _scroll.ScrollToEnd();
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
        var shown = all.Where(n => _cat == "" || n.Cat == _cat).OrderBy(n => n.Ts).ThenBy(n => n.Id).ToList();
        var items = new List<UIElement?>();
        _cats.Content = all.Count == 0 ? null : Ui.Chips([("", $"Все {all.Count}"), .. cats], _cat, c =>
        {
            (_cat, _atEnd) = (c, true);
            Reload();
            _scroll.ScrollToEnd();
        });
        if (all.Count > 0) items.Add(Ui.Button("🗑 Очистить историю", () =>
        {
            if (MessageBox.Show("Удалить с этого ПК всю историю сообщений? В Telegram она останется.", AppInfo.Title,
                MessageBoxButton.OKCancel, MessageBoxImage.Question) != MessageBoxResult.OK) return;
            _cat = "";
            _store.Clear();
            Reload();
        }));
        if (shown.Count == 0) items.Add(Ui.Text(all.Count == 0 ? "Пока ничего не пришло. Здесь будут сообщения бота, по видам." : "Таких сообщений нет."));
        foreach (var day in shown.GroupBy(n => Fmt.At(n.Ts).Date))
        {
            items.Add(Ui.Text(day.Key.ToString("d MMMM, dddd", new System.Globalization.CultureInfo("ru")), bold: true));
            items.AddRange(day.Select(n => Ui.CardButton(NoteText(n, 3), n.Head, () => _open(n))));
        }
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
