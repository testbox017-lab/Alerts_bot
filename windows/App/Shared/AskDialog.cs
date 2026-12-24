using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Изменение в боте: вопрос → проверка Windows Hello (если включена) → запрос → итог. Удаление спрашивает дважды.</summary>
public class AskDialog : Window
{
    /// <summary>Проверка перед изменением: null — можно, иначе — почему нет.</summary>
    public static Func<Window, Task<string?>>? Guard { get; set; }

    private readonly ContentControl _body = new() { Focusable = false };
    private readonly StackPanel _buttons = new() { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 16, 0, 0) };
    private readonly Func<Task<string>> _action;
    private bool _closed;

    /// <summary>Бот изменение принял.</summary>
    public bool Done { get; private set; }

    /// <summary>Запрос отправлен: даже без ответа данные могли измениться.</summary>
    public bool Sent { get; private set; }

    /// <param name="action">Сам запрос; возвращает итог для человека или пустую строку.</param>
    public AskDialog(string question, Func<Task<string>> action, bool danger = false, string yes = "Да")
    {
        _action = action;
        Title = AppInfo.Title;
        (Width, MaxHeight, SizeToContent) = (480, 600, SizeToContent.Height);
        (ResizeMode, ShowInTaskbar) = (ResizeMode.NoResize, false);
        WindowStartupLocation = WindowStartupLocation.CenterOwner;
        FontFamily = SystemFonts.MessageFontFamily;
        var d = new DockPanel { Margin = new Thickness(20) };
        DockPanel.SetDock(_buttons, Dock.Bottom);
        d.Children.Add(_buttons);
        d.Children.Add(new ScrollViewer { Content = _body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false });
        Content = d;
        Closed += (_, _) => _closed = true;
        Ask(question, danger, yes);
    }

    /// <summary>Спросить поверх главного окна. true — запрос ушёл, экран пора перечитать.</summary>
    public static bool Run(string question, Func<Task<string>> action, bool danger = false, string yes = "Да")
    {
        var d = new AskDialog(question, action, danger, yes) { Owner = Application.Current.Windows.OfType<MainWindow>().FirstOrDefault() };
        d.ShowDialog();
        return d.Sent;
    }

    private void Ask(string question, bool danger, string yes, string? error = null) =>
        Set(Ui.Column(12, Ui.Text(question), error == null ? null : Ui.Error(error)), Close("Отмена"),
            Ui.Button(yes, () => { if (danger) Again(question); else Go(question, yes); }, accent: true));

    /// <summary>Второй вопрос. Двойное нажатие первой кнопки по его кнопке попасть не должно.</summary>
    private async void Again(string question)
    {
        var yes = Ui.Button("Точно, да", () => Go(question, "Да"), accent: true);
        yes.IsEnabled = false;
        Set(Ui.Column(12, Ui.Text("Точно?", 16, bold: true), Ui.Text(question)), Close("Отмена"), yes);
        await Task.Delay(1000);
        yes.IsEnabled = true;
    }

    private async void Go(string question, string yes)
    {
        if (Guard != null)
        {
            Set(Ui.Text("Подтвердите, что это вы…"), Close("Отмена"));
            var no = await Guard(this);
            if (_closed) return;
            if (no != null) { Ask(question, false, yes, no); return; }
        }
        Set(Ui.Column(12, Ui.Text("Отправляю…"), new ProgressBar { IsIndeterminate = true, Height = 4 }), Close("Закрыть"));
        Sent = true;
        try
        {
            var text = await _action();
            Done = true;
            if (text == "") Close();
            else Set(Ui.Text(char.ToUpper(text[0]) + text[1..]), Close("Закрыть"));
        }
        catch (ApiError e)
        {
            Set(Ui.Error(e.Message + (e.Code == 0 ? "\n\nИзменение могло уже дойти до бота: проверьте, прежде чем повторять." : "")), Close("Закрыть"));
        }
    }

    private Button Close(string text)
    {
        var b = Ui.Button(text, Close);
        b.IsCancel = true;   // Esc
        return b;
    }

    private void Set(UIElement body, params Button[] buttons)
    {
        if (_closed) return;
        _body.Content = body;
        _buttons.Children.Clear();
        foreach (var b in buttons)
        {
            b.Margin = new Thickness(8, 0, 0, 0);
            _buttons.Children.Add(b);
        }
        buttons[0].Focus();   // Enter по привычке ничего не должен менять
    }
}

/// <summary>Окно с полями: имя, поиск, новая рассылка.</summary>
public class FormDialog : Window
{
    /// <param name="ok">Нажали кнопку; true — закрыть окно.</param>
    public FormDialog(string title, UIElement body, string? yes = null, Func<bool>? ok = null)
    {
        Title = title;
        (Width, MaxHeight, SizeToContent) = (520, 700, SizeToContent.Height);
        (ResizeMode, ShowInTaskbar) = (ResizeMode.NoResize, false);
        WindowStartupLocation = WindowStartupLocation.CenterOwner;
        FontFamily = SystemFonts.MessageFontFamily;
        var cancel = Ui.Button(yes == null ? "Закрыть" : "Отмена", Close);
        cancel.IsCancel = true;
        var buttons = Ui.Row(8, cancel);
        if (yes != null)
        {
            var b = Ui.Button(yes, () => { if (ok!()) DialogResult = true; }, accent: true);
            b.IsDefault = true;
            b.Margin = new Thickness(8, 0, 0, 0);
            buttons.Children.Add(b);
        }
        (buttons.HorizontalAlignment, buttons.Margin) = (HorizontalAlignment.Right, new Thickness(0, 16, 0, 0));
        var d = new DockPanel { Margin = new Thickness(20) };
        DockPanel.SetDock(buttons, Dock.Bottom);
        d.Children.Add(buttons);
        d.Children.Add(new ScrollViewer { Content = body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false });
        Content = d;
        Owner = Application.Current.Windows.OfType<MainWindow>().FirstOrDefault();
    }

    /// <summary>true — подтвердили.</summary>
    public bool Ask() => ShowDialog() == true;
}
