using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Подключение ссылкой из бота (/app add ПК). Камеры для QR-кода на ПК нет — ссылка под ним копируется нажатием.</summary>
public class SetupPage : UserControl
{
    public SetupPage(Shell shell)
    {
        Focusable = false;
        var status = new ContentControl { Focusable = false };
        var tailscale = new CheckBox { Content = Ui.Text("Подключаться через Tailscale (он должен быть включён на этом ПК)") };
        Button? paste = null;
        paste = Ui.Button("📋 Вставить ссылку", async () =>
        {
            var text = ClipText();
            var c = ConnectLink.Parse(text, tailscale.IsChecked == true, out var error);
            if (c == null) { status.Content = Ui.Error(error); return; }
            paste!.IsEnabled = false;
            status.Content = Ui.Text($"Подключаюсь к {c.Url}…");
            try
            {
                var done = await ConnectLink.ConnectAsync(c);
                if (ClipText() == text) try { Clipboard.Clear(); } catch (COMException) { }   // в буфере остался токен
                shell.Use(done.Conn, done.Me);
            }
            catch (ApiError e) { status.Content = Ui.Error(e.Message); }
            finally { paste.IsEnabled = true; }
        }, accent: true);
        var body = Ui.Column(12,
            shell.SetupNotice == null ? null : Ui.Error(shell.SetupNotice),
            Ui.Title("Подключение к боту"),
            Ui.Text("1. В Telegram, в чате с ботом, отправьте команду:"),
            Ui.BotText($"<code>{Brand.AddCommand}</code>"),
            Brand.AddNote == "" ? null : Ui.Small(Brand.AddNote),
            Ui.Text($"2. Бот пришлёт QR-код. Нажмите на ссылку под ним ({Brand.LinkScheme}://…): она скопируется."),
            Ui.Text("3. Вернитесь сюда и нажмите кнопку. Ссылка действует несколько минут и только один раз."),
            paste, status, Brand.HasTailscale ? tailscale : null,
            Ui.Small("ПК — отдельное устройство: дайте ему своё имя. Команда с именем телефона отключила бы телефон. " +
                     (Brand.HasTailscale ? "Без галочки приложение" : "Приложение") + " ходит к боту через интернет (HTTPS), ставить ничего не нужно."));
        body.MaxWidth = 680;
        body.HorizontalAlignment = HorizontalAlignment.Left;
        body.Margin = new Thickness(0, 0, 18, 20);
        Content = new ScrollViewer { Content = body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false };
    }

    private static string ClipText()
    {
        try { return Clipboard.GetText(); }
        catch (COMException) { return ""; }   // буфер занят другой программой
    }
}
