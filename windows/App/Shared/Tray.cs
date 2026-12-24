using BotApp.Core;
using Drawing = System.Drawing;
using Forms = System.Windows.Forms;

namespace BotApp.Win;

/// <summary>Значок в трее: красная точка — идёт тревога, серая — нет связи с ботом.</summary>
public sealed class Tray : IDisposable
{
    private readonly Shell _shell;
    private readonly Forms.NotifyIcon _icon;
    private readonly Drawing.Icon _plain, _alarm, _gray;
    private readonly Forms.ToolStripMenuItem _pause;

    public Tray(Shell shell)
    {
        _shell = shell;
        using (var s = System.Windows.Application.GetResourceStream(AppInfo.Icon).Stream)
            _plain = new Drawing.Icon(s, Forms.SystemInformation.SmallIconSize);
        _alarm = Dot(_plain, Drawing.Color.FromArgb(230, 40, 40));
        _gray = Dot(_plain, Drawing.Color.Gray);

        var menu = new Forms.ContextMenuStrip();
        menu.Items.Add("Открыть", null, (_, _) => shell.ShowWindow()).Font = new Drawing.Font(menu.Font, Drawing.FontStyle.Bold);
        menu.Items.Add("Проверить сейчас", null, (_, _) => shell.CheckNow());
        _pause = new Forms.ToolStripMenuItem("Пауза уведомлений");
        _pause.DropDownItems.Add("На 1 час", null, (_, _) => shell.Pause(DateTimeOffset.Now.AddHours(1)));
        _pause.DropDownItems.Add("На 3 часа", null, (_, _) => shell.Pause(DateTimeOffset.Now.AddHours(3)));
        _pause.DropDownItems.Add("До 8:00", null, (_, _) => shell.Pause(NextMorning(DateTime.Now)));
        _pause.DropDownItems.Add("Снять паузу", null, (_, _) => shell.Pause(null));
        menu.Items.Add(_pause);
        menu.Items.Add(new Forms.ToolStripSeparator());
        menu.Items.Add("Выход", null, (_, _) => shell.Quit());
        menu.Opening += (_, _) => _pause.Text = shell.Settings.Paused ? $"Пауза до {Fmt.Time(shell.Settings.PauseUntil!.Value)}" : "Пауза уведомлений";

        _icon = new Forms.NotifyIcon { Icon = _gray, Text = AppInfo.Title, ContextMenuStrip = menu, Visible = true };
        _icon.MouseClick += (_, e) => { if (e.Button == Forms.MouseButtons.Left) shell.ShowWindow(); };
        _icon.BalloonTipClicked += (_, _) => shell.ShowWindow();
    }

    public static DateTimeOffset NextMorning(DateTime now) => now.Hour < 8 ? now.Date.AddHours(8) : now.Date.AddDays(1).AddHours(8);

    /// <param name="alarm">Что происходит прямо сейчас («тревог: 2») или null.</param>
    public void Update(string? alarm, FeedState? state)
    {
        var link = state is FeedState.Ok;
        _icon.Icon = !link ? _gray : alarm != null ? _alarm : _plain;
        _icon.Text = AppInfo.Title + (state == null ? ": не подключено" : state == FeedState.OldBot ? ": обновите бота" : !link ? ": нет связи с ботом" : alarm != null ? ": " + alarm : "");
    }

    public void Balloon(string title, string text) =>
        _icon.ShowBalloonTip(10_000, title, text == "" ? " " : text.Length > 250 ? text[..249] + "…" : text, Forms.ToolTipIcon.None);

    private static Drawing.Icon Dot(Drawing.Icon from, Drawing.Color color)
    {
        using var bmp = from.ToBitmap();
        using (var g = Drawing.Graphics.FromImage(bmp))
        using (var b = new Drawing.SolidBrush(color))
        {
            g.SmoothingMode = Drawing.Drawing2D.SmoothingMode.AntiAlias;
            var d = bmp.Width * 0.56f;
            g.FillEllipse(Drawing.Brushes.White, bmp.Width - d, bmp.Height - d, d, d);
            g.FillEllipse(b, bmp.Width - d + 1, bmp.Height - d + 1, d - 2, d - 2);
        }
        return Drawing.Icon.FromHandle(bmp.GetHicon());   // живёт столько же, сколько приложение
    }

    public void Dispose()
    {
        _icon.Visible = false;
        _icon.Dispose();
    }
}
