using System.Diagnostics;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Media;
using BotApp.Core;
using Span = System.Windows.Documents.Span;

namespace BotApp.Win;

/// <summary>Кирпичики экранов: текст бота, карточки, кнопки. Цвета — из темы Windows (светлая и тёмная).</summary>
public static class Ui
{
    public static readonly FontFamily Mono = new("Cascadia Mono, Consolas");

    // ---------- текст ----------

    // WPF рисует эмодзи одним цветом, поэтому 🟢 и 🔴 не отличить. Значки состояния красим сами, кружки — точкой «●».
    private static readonly Dictionary<string, (string Show, string Brush)> Marks = new()
    {
        ["🟢"] = ("●", "SystemFillColorSuccessBrush"), ["🔴"] = ("●", "SystemFillColorCriticalBrush"),
        ["🟡"] = ("●", "SystemFillColorCautionBrush"), ["🟠"] = ("●", "SystemFillColorCautionBrush"),
        ["✅"] = ("✅", "SystemFillColorSuccessBrush"), ["❌"] = ("❌", "SystemFillColorCriticalBrush"),
        ["⚠"] = ("⚠", "SystemFillColorCautionBrush"), ["🚨"] = ("🚨", "SystemFillColorCriticalBrush"),
        ["⛔"] = ("⛔", "SystemFillColorCriticalBrush"), ["🚫"] = ("🚫", "SystemFillColorCriticalBrush"),
    };

    // В обычном шрифте это тонкая стрелка, почти не видная рядом с другими значками
    private static readonly FontFamily Emoji = new("Segoe UI Emoji");

    private static IEnumerable<Inline> Runs(string text, bool tint = true)
    {
        text = text.Replace("\uFE0F", "");   // «цветной вид» значка: WPF его не умеет и рисует пустой квадрат
        var plain = 0;
        for (var i = 0; i < text.Length;)
        {
            var len = char.IsSurrogatePair(text, i) ? 2 : 1;
            if (text[i] == '⬆')
            {
                if (i > plain) yield return new Run(text[plain..i]);
                yield return new Run("⬆") { FontFamily = Emoji };
                plain = i + len;
            }
            else if (tint && Marks.TryGetValue(text.Substring(i, len), out var m))
            {
                if (i > plain) yield return new Run(text[plain..i]);
                var r = new Run(m.Show);
                r.SetResourceReference(TextElement.ForegroundProperty, m.Brush);
                yield return r;
                plain = i + len;
            }
            i += len;
        }
        if (plain < text.Length) yield return new Run(text[plain..]);
    }

    public static TextBlock Text(string text, double size = 14, bool bold = false, string? brush = null, bool wrap = true, bool tint = true)
    {
        var t = new TextBlock { FontSize = size, TextWrapping = wrap ? TextWrapping.Wrap : TextWrapping.NoWrap };
        if (!wrap) t.TextTrimming = TextTrimming.CharacterEllipsis;
        if (bold) t.FontWeight = FontWeights.SemiBold;
        if (brush != null) t.SetResourceReference(TextBlock.ForegroundProperty, brush);
        t.Inlines.AddRange(Runs(text, tint));
        return t;
    }

    /// <summary>Поменять текст на месте.</summary>
    public static void Set(TextBlock t, string text)
    {
        t.Inlines.Clear();
        t.Inlines.AddRange(Runs(text));
    }

    public static TextBlock Small(string text) => Text(text, 12, brush: "TextFillColorSecondaryBrush");
    public static TextBlock Title(string text) => Text(text, 18, bold: true);
    public static TextBlock Error(string text) => Text(text, brush: "SystemFillColorCriticalBrush");

    /// <summary>Сообщение бота: выделяется мышью, ссылки открываются в браузере. wide — таблица, строки не переносить.</summary>
    public static FrameworkElement BotText(string html, bool wide = false)
    {
        var p = new Paragraph { Margin = new Thickness(0), LineHeight = 21 };
        foreach (var s in TgHtml.Parse(html))
        {
            Span box = s.Url != null ? new Hyperlink { NavigateUri = new Uri(s.Url) } : new Span();
            if (box is Hyperlink h)
            {
                h.ToolTip = s.Url;
                h.RequestNavigate += (_, e) => { OpenUrl(e.Uri.AbsoluteUri); e.Handled = true; };
            }
            box.Inlines.AddRange(Runs(s.Text));
            if (s.Style.HasFlag(TextStyle.Bold)) box.FontWeight = FontWeights.SemiBold;
            if (s.Style.HasFlag(TextStyle.Italic)) box.FontStyle = FontStyles.Italic;
            if (s.Style.HasFlag(TextStyle.Underline)) box.TextDecorations = TextDecorations.Underline;
            if (s.Style.HasFlag(TextStyle.Strike)) box.TextDecorations = TextDecorations.Strikethrough;
            if (s.Style.HasFlag(TextStyle.Code)) { box.FontFamily = Mono; box.FontSize = 13; }
            p.Inlines.Add(box);
        }
        var doc = new FlowDocument(p) { PagePadding = new Thickness(0), FontFamily = SystemFonts.MessageFontFamily, FontSize = 14, TextAlignment = TextAlignment.Left };
        doc.SetResourceReference(FlowDocument.ForegroundProperty, "TextFillColorPrimaryBrush");
        if (wide)
        {
            var longest = TgHtml.Plain(html).Split('\n').Max(l => l.Length);
            doc.PageWidth = Math.Max(300, longest * 9 + 20);
            doc.PagePadding = new Thickness(0, 0, 0, 14);   // место для полосы прокрутки: она ложится поверх текста
        }
        var box2 = new RichTextBox(doc)
        {
            IsReadOnly = true, IsDocumentEnabled = true, Padding = new Thickness(0), MinHeight = 0,
            HorizontalScrollBarVisibility = wide ? ScrollBarVisibility.Auto : ScrollBarVisibility.Disabled,
            VerticalScrollBarVisibility = ScrollBarVisibility.Disabled, Focusable = true,
        };
        box2.SetResourceReference(Control.TemplateProperty, "PlainText");
        PassWheel(box2);
        return box2;
    }

    /// <summary>Поле с текстом забирает колесо мыши себе — отдать его странице.</summary>
    private static void PassWheel(UIElement e) => e.PreviewMouseWheel += (_, a) =>
    {
        if (a.Handled || VisualTreeHelper.GetParent(e) is not UIElement parent) return;
        a.Handled = true;
        parent.RaiseEvent(new MouseWheelEventArgs(a.MouseDevice, a.Timestamp, a.Delta) { RoutedEvent = UIElement.MouseWheelEvent });
    };

    // ---------- раскладка ----------

    public static StackPanel Column(double gap, params UIElement?[] items) => Stack(Orientation.Vertical, gap, items);
    public static StackPanel Row(double gap, params UIElement?[] items) => Stack(Orientation.Horizontal, gap, items);

    private static StackPanel Stack(Orientation o, double gap, UIElement?[] items)
    {
        var p = new StackPanel { Orientation = o };
        foreach (var e in items)
        {
            if (e == null) continue;
            if (p.Children.Count > 0 && e is FrameworkElement f)
                f.Margin = o == Orientation.Vertical ? new Thickness(0, gap, 0, 0) : new Thickness(gap, 0, 0, 0);
            p.Children.Add(e);
        }
        return p;
    }

    public static Border Card(UIElement child, string background = "CardBackgroundFillColorDefaultBrush")
    {
        var b = new Border { Child = child, Padding = new Thickness(16, 12, 16, 14), CornerRadius = new CornerRadius(8), BorderThickness = new Thickness(1) };
        b.SetResourceReference(Border.BackgroundProperty, background);
        b.SetResourceReference(Border.BorderBrushProperty, "CardStrokeColorDefaultBrush");
        return b;
    }

    /// <summary>Карточка-кнопка: мышью, Tab и Enter.</summary>
    public static Button CardButton(UIElement child, string name, Action click)
    {
        var b = new Button
        {
            Content = child, HorizontalAlignment = HorizontalAlignment.Stretch, HorizontalContentAlignment = HorizontalAlignment.Stretch,
            Padding = new Thickness(14, 10, 14, 12),
        };
        System.Windows.Automation.AutomationProperties.SetName(b, name);
        b.Click += (_, _) => click();
        return b;
    }

    public static Button Button(string text, Action click, bool accent = false)
    {
        var b = new Button { Content = Text(text, wrap: false), HorizontalAlignment = HorizontalAlignment.Left, Padding = new Thickness(12, 6, 12, 6) };
        if (accent) b.SetResourceReference(FrameworkElement.StyleProperty, "AccentButtonStyle");
        if (accent) ((TextBlock)b.Content).SetResourceReference(TextBlock.ForegroundProperty, "TextOnAccentFillColorPrimaryBrush");
        System.Windows.Automation.AutomationProperties.SetName(b, text);
        b.Click += (_, _) => click();
        return b;
    }

    /// <summary>Кнопки в ряд, лишние — на следующую строку.</summary>
    public static WrapPanel Buttons(params Button?[] buttons)
    {
        var p = new WrapPanel();
        foreach (var b in buttons.OfType<Button>()) { b.Margin = new Thickness(0, 0, 8, 4); p.Children.Add(b); }
        return p;
    }

    public static TextBox Input(string text = "", int max = 100, double width = double.NaN)
    {
        var t = new TextBox { Text = text, MaxLength = max, FontSize = 14, Padding = new Thickness(8, 6, 8, 6) };
        if (!double.IsNaN(width)) (t.Width, t.HorizontalAlignment) = (width, HorizontalAlignment.Left);
        return t;
    }

    /// <summary>Подпись и под ней поле.</summary>
    public static StackPanel Field(string label, UIElement field, string? hint = null)
    {
        System.Windows.Automation.AutomationProperties.SetName(field, label);
        return Column(4, Text(label, 13), field, hint == null ? null : Small(hint));
    }

    /// <summary>Выпадающий список.</summary>
    public static ComboBox Pick<T>(IEnumerable<(T Value, string Text)> items, T selected, Action<T> pick)
    {
        var list = items.ToList();
        var c = new ComboBox { ItemsSource = list.Select(x => x.Text).ToList(), MinWidth = 110, HorizontalAlignment = HorizontalAlignment.Left };
        c.SelectedIndex = list.FindIndex(x => Equals(x.Value, selected));
        c.SelectionChanged += (_, _) => { if (c.SelectedIndex >= 0) pick(list[c.SelectedIndex].Value); };
        return c;
    }

    /// <summary>Кнопки, из которых нажаты любые. set возвращает false — изменение не принято, кнопка остаётся как была.</summary>
    public static WrapPanel Toggles<T>(IEnumerable<(T Value, string Text, bool On)> items, Func<T, bool, bool> set, bool enabled = true)
    {
        var p = new WrapPanel();
        foreach (var (value, text, on) in items)
        {
            var b = new ToggleButton { Content = Text(text, 13, wrap: false, tint: false), IsChecked = on, IsEnabled = enabled, Margin = new Thickness(0, 0, 4, 8), Padding = new Thickness(8, 5, 8, 5) };
            System.Windows.Automation.AutomationProperties.SetName(b, text);
            void Paint() => ((TextBlock)b.Content).SetResourceReference(TextBlock.ForegroundProperty, !b.IsEnabled ? "TextFillColorDisabledBrush"
                : b.IsChecked == true ? "TextOnAccentFillColorPrimaryBrush" : "TextFillColorPrimaryBrush");
            Paint();
            b.Click += (_, _) => { if (!set(value, b.IsChecked == true)) b.IsChecked = b.IsChecked != true; Paint(); };
            p.Children.Add(b);
        }
        return p;
    }

    /// <summary>Таблица: у каждой строки ячейки по столбцам ширины widths (звёздочки), между строками — линии.</summary>
    public static Grid Table(double[] widths, IEnumerable<(UIElement?[] Cells, Action? Click)> rows)
    {
        var g = new Grid();
        foreach (var w in widths) g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(w, GridUnitType.Star) });
        var n = 0;
        foreach (var (cells, click) in rows)
        {
            g.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            var line = new Border { BorderThickness = new Thickness(0, n == 0 ? 0 : 1, 0, 0), Background = System.Windows.Media.Brushes.Transparent };
            line.SetResourceReference(Border.BorderBrushProperty, "DividerStrokeColorDefaultBrush");
            Grid.SetRow(line, n);
            Grid.SetColumnSpan(line, widths.Length);
            g.Children.Add(line);
            for (var i = 0; i < cells.Length; i++)
            {
                if (cells[i] is not FrameworkElement c) continue;
                c.Margin = new Thickness(i == 0 ? 0 : 12, 6, 0, 6);
                c.VerticalAlignment = VerticalAlignment.Center;
                if (i > 0) c.HorizontalAlignment = HorizontalAlignment.Right;
                Grid.SetRow(c, n);
                Grid.SetColumn(c, i);
                g.Children.Add(c);
                if (click != null) { c.Cursor = Cursors.Hand; c.MouseLeftButtonUp += (_, _) => click(); }
            }
            if (click != null) { line.Cursor = Cursors.Hand; line.MouseLeftButtonUp += (_, _) => click(); }
            n++;
        }
        return g;
    }

    /// <summary>Список, который не растягивается на всё широкое окно.</summary>
    public static T Narrow<T>(T e, double max = 860) where T : FrameworkElement
    {
        (e.MaxWidth, e.HorizontalAlignment) = (max, HorizontalAlignment.Left);
        return e;
    }

    public static CheckBox Check(string text, bool on, Action<bool> set)
    {
        var c = new CheckBox { Content = Text(text), IsChecked = on };
        c.Click += (_, _) => set(c.IsChecked == true);
        return c;
    }

    /// <summary>Ряд кнопок, из которых нажата одна.</summary>
    public static WrapPanel Chips<T>(IEnumerable<(T Value, string Text)> items, T selected, Action<T> pick) where T : notnull
    {
        var p = new WrapPanel();
        var group = Guid.NewGuid().ToString();
        foreach (var (value, text) in items)
        {
            var r = new RadioButton { Content = Text(text, 13, wrap: false, tint: false), GroupName = group, IsChecked = value.Equals(selected), Margin = new Thickness(0, 0, 4, 8), Padding = new Thickness(8, 5, 8, 5) };
            r.SetResourceReference(FrameworkElement.StyleProperty, typeof(ToggleButton));
            // у нажатой кнопки фон — цвет Windows, и подпись должна поменяться вместе с ним
            void Paint() => ((TextBlock)r.Content).SetResourceReference(TextBlock.ForegroundProperty,
                r.IsChecked == true ? "TextOnAccentFillColorPrimaryBrush" : "TextFillColorPrimaryBrush");
            Paint();
            r.Checked += (_, _) => { Paint(); pick(value); };
            r.Unchecked += (_, _) => Paint();
            p.Children.Add(r);
        }
        return p;
    }

    public static void OpenUrl(string url)
    {
        if (TgHtml.IsWebLink(url)) Shell(url);
    }

    /// <summary>Открыть средствами Windows. Только свои постоянные адреса и проверенные https-ссылки.</summary>
    public static void Shell(string target)
    {
        try { Process.Start(new ProcessStartInfo(target) { UseShellExecute = true })?.Dispose(); }
        catch (Exception e) when (e is System.ComponentModel.Win32Exception or InvalidOperationException) { Log.Write("Не открылось: " + e.Message); }
    }
}
