using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Карта бота: сейчас, за сутки (все типы или один) и по часам.</summary>
public class MapPage : UserControl, IPage, ILive
{
    private record Shot(byte[] Image, List<Named> Types);

    private readonly BotApi _api;
    private readonly ContentControl _map = new() { Focusable = false };
    private string _mode = "now";
    private string _type = "";

    public MapPage(BotApi api)
    {
        _api = api;
        var d = new DockPanel();
        var modes = Ui.Chips([("now", "Сейчас"), ("day", "За сутки"), ("hours", "По часам")], _mode, m => { _mode = m; Open(); });
        DockPanel.SetDock(modes, Dock.Top);
        d.Children.Add(modes);
        d.Children.Add(_map);
        Content = d;
        Open();
    }

    public void Reload() => MainWindow.FindPage(_map)?.Reload();

    /// <summary>Сама обновляется только карта «сейчас».</summary>
    public void Auto() { if (_mode == "now") Reload(); }

    private void Open() => _map.Content = _mode switch
    {
        "day" => new Loader<Shot>(_api, async (a, ct) =>
        {
            var types = (await a.MapTypes(ct)).Types ?? [];
            if (types.All(t => t.Id != _type)) _type = "";
            return new(await a.Map24(_type, ct), types);
        }, s => Day(s), fill: true),
        "hours" => new Loader<Shot>(_api, async (a, ct) => new(await a.MapGif(ct), []), s => new GifView(s.Image), fill: true),
        _ => new Loader<Shot>(_api, async (a, ct) => new(await a.Map(ct), []), s => new ZoomView(Bitmap(s.Image)), fill: true),
    };

    private UIElement Day(Shot s)
    {
        var view = new ZoomView(Bitmap(s.Image));
        if (s.Types.Count < 2) return view;
        var d = new DockPanel();
        var chips = Ui.Chips([("", "Все типы"), .. s.Types.Select(t => (t.Id, t.Name))], _type, t => { _type = t; Reload(); });
        DockPanel.SetDock(chips, Dock.Top);
        d.Children.Add(chips);
        d.Children.Add(view);
        return d;
    }

    private static BitmapSource Bitmap(byte[] png)
    {
        var b = new BitmapImage();
        b.BeginInit();
        b.CacheOption = BitmapCacheOption.OnLoad;
        b.StreamSource = new MemoryStream(png);
        b.EndInit();
        b.Freeze();
        return b;
    }
}

/// <summary>Картинка по размеру окна; колесо мыши приближает, приближенную можно двигать.</summary>
public class ZoomView : Border
{
    private const double Max = 8;
    private readonly Image _image;
    private readonly ScaleTransform _scale = new(1, 1);
    private readonly TranslateTransform _move = new();
    private Point? _drag;

    public ImageSource Source { set => _image.Source = value; }

    public ZoomView(ImageSource source)
    {
        _image = new Image
        {
            Source = source, Stretch = Stretch.Uniform, VerticalAlignment = VerticalAlignment.Top, HorizontalAlignment = HorizontalAlignment.Left,
            RenderTransform = new TransformGroup { Children = { _scale, _move } },
        };
        RenderOptions.SetBitmapScalingMode(_image, BitmapScalingMode.HighQuality);
        ClipToBounds = true;
        Background = Brushes.Transparent;
        ToolTip = "Колесо мыши — приблизить, двойной щелчок — как было";
        ToolTipService.SetInitialShowDelay(this, 1500);
        Child = _image;
        MouseWheel += (_, e) => { Zoom(e.GetPosition(this), e.Delta > 0 ? 1.25 : 0.8); e.Handled = true; };
        MouseLeftButtonDown += (_, e) =>
        {
            if (e.ClickCount == 2) { Zoom(e.GetPosition(this), _scale.ScaleX > 1 ? 0 : 2.5); return; }
            if (_scale.ScaleX <= 1) return;
            _drag = e.GetPosition(this);
            CaptureMouse();
        };
        MouseMove += (_, e) =>
        {
            if (_drag is not { } from) return;
            var to = e.GetPosition(this);
            Place(_move.X + to.X - from.X, _move.Y + to.Y - from.Y);
            _drag = to;
        };
        MouseLeftButtonUp += (_, _) => ReleaseMouseCapture();
        LostMouseCapture += (_, _) => _drag = null;
        SizeChanged += (_, _) => Place(_move.X, _move.Y);
    }

    /// <summary>Приблизить так, чтобы место под мышью осталось под ней.</summary>
    private void Zoom(Point at, double by)
    {
        var was = _scale.ScaleX;
        var now = Math.Clamp(was * by, 1, Max);
        _scale.ScaleX = _scale.ScaleY = now;
        Place(at.X - (at.X - _move.X) * now / was, at.Y - (at.Y - _move.Y) * now / was);
        Cursor = now > 1 ? Cursors.SizeAll : null;
    }

    /// <summary>Не дальше краёв картинки.</summary>
    private void Place(double x, double y)
    {
        _move.X = Math.Clamp(x, Math.Min(0, ActualWidth - _image.ActualWidth * _scale.ScaleX), 0);
        _move.Y = Math.Clamp(y, Math.Min(0, ActualHeight - _image.ActualHeight * _scale.ScaleX), 0);
    }
}

/// <summary>Анимация по часам: пуск, пауза и ползунок по кадрам. Сам WPF у GIF показывает только первый кадр.</summary>
public class GifView : DockPanel
{
    private static readonly TimeSpan Step = TimeSpan.FromMilliseconds(500);
    private static readonly TimeSpan Last = TimeSpan.FromSeconds(3);

    public GifView(byte[] gif)
    {
        var frames = Frames(gif);
        var view = new ZoomView(frames[0]);
        var timer = new DispatcherTimer { Interval = Step };
        var slider = new Slider { Maximum = frames.Count - 1, SmallChange = 1, LargeChange = 1, IsSnapToTickEnabled = true, TickFrequency = 1, VerticalAlignment = VerticalAlignment.Center };
        System.Windows.Automation.AutomationProperties.SetName(slider, "Кадр");
        Button play = null!;
        void Run(bool on)
        {
            timer.IsEnabled = on;
            play.Content = Ui.Text(on ? "⏸ Пауза" : "▶ Пуск", wrap: false);
        }
        play = Ui.Button("⏸ Пауза", () => Run(!timer.IsEnabled));
        play.Margin = new Thickness(0, 0, 12, 0);
        slider.ValueChanged += (_, e) => view.Source = frames[(int)e.NewValue];
        slider.PreviewMouseDown += (_, _) => Run(false);
        slider.PreviewKeyDown += (_, _) => Run(false);
        timer.Tick += (_, _) =>
        {
            slider.Value = slider.Value >= slider.Maximum ? 0 : slider.Value + 1;
            timer.Interval = slider.Value >= slider.Maximum ? Last : Step;
        };
        Loaded += (_, _) => Run(frames.Count > 1);
        Unloaded += (_, _) => timer.Stop();

        var bar = new DockPanel { Margin = new Thickness(0, 0, 0, 10) };
        SetDock(play, Dock.Left);
        bar.Children.Add(play);
        bar.Children.Add(slider);
        SetDock(bar, Dock.Top);
        Children.Add(bar);
        Children.Add(view);
    }

    /// <summary>Кадры целиком: в GIF от Pillow каждый следующий хранит только изменившуюся часть.</summary>
    public static List<BitmapSource> Frames(byte[] gif)
    {
        var dec = new GifBitmapDecoder(new MemoryStream(gif), BitmapCreateOptions.PreservePixelFormat, BitmapCacheOption.OnLoad);
        var (w, h) = (dec.Frames[0].PixelWidth, dec.Frames[0].PixelHeight);
        var res = new List<BitmapSource>();
        foreach (var f in dec.Frames)
        {
            int At(string name) => (f.Metadata as BitmapMetadata)?.GetQuery("/imgdesc/" + name) is ushort v ? v : 0;
            var v = new DrawingVisual();
            using (var c = v.RenderOpen())
            {
                if (res.Count > 0) c.DrawImage(res[^1], new Rect(0, 0, w, h));
                c.DrawImage(f, new Rect(At("Left"), At("Top"), f.PixelWidth, f.PixelHeight));
            }
            var full = new RenderTargetBitmap(w, h, 96, 96, PixelFormats.Pbgra32);
            full.Render(v);
            full.Freeze();
            res.Add(full);
        }
        return res;
    }
}
