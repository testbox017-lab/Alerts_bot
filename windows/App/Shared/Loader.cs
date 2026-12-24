using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Экран, который можно перечитать (F5, кнопка, новое сообщение бота).</summary>
public interface IPage
{
    void Reload();
}

/// <summary>Экран, который сам решает, что перечитать раз в минуту и по новому сообщению.</summary>
public interface ILive
{
    void Auto();
}

/// <summary>Загрузка данных бота с прокруткой, временем и текстом ошибки. Сразу показывает последний ответ, сохранённый на
/// ПК; он же остаётся, если связи нет. Прежние данные не пропадают, пока не придут новые, а такие же экран не
/// перерисовывают: выделенный текст и место прокрутки остаются.</summary>
public class Loader<T> : UserControl, IPage where T : class
{
    private readonly BotApi _api;
    private readonly Func<BotApi, CancellationToken, Task<T>> _load;
    private readonly Func<T, UIElement> _render;
    private readonly ContentControl _status = new();
    private readonly ContentControl _body = new() { Focusable = false };
    private CancellationTokenSource? _cts;
    private byte[]? _shown;
    private DateTimeOffset? _at;

    /// <summary>Идёт ли загрузка — для снимков экранов и тестов.</summary>
    public bool Busy { get; private set; }

    /// <summary>Данные пришли те же, экран не перерисован: обновить то, что зависит от времени.</summary>
    public Action? Same { get; set; }

    /// <param name="fill">Содержимое само прокручивается и занимает весь экран.</param>
    public Loader(BotApi api, Func<BotApi, CancellationToken, Task<T>> load, Func<T, UIElement> render, bool fill = false)
    {
        (_api, _load, _render) = (api, load, render);
        Focusable = false;
        _status.Focusable = false;
        _status.Margin = new Thickness(0, 0, 0, 10);
        var dock = new DockPanel { Margin = new Thickness(0, 0, 18, 20) };
        DockPanel.SetDock(_status, Dock.Top);
        dock.Children.Add(_status);
        dock.Children.Add(_body);
        if (!fill) _body.VerticalAlignment = VerticalAlignment.Top;   // карточка — по тексту, а не до низа окна
        Content = fill ? dock : new ScrollViewer { Content = dock, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false };
        Loaded += (_, _) => { if (_cts == null) Reload(); };
        Unloaded += (_, _) => { _cts?.Cancel(); _cts = null; };
    }

    public async void Reload()
    {
        _cts?.Cancel();
        var cts = _cts = new CancellationTokenSource();
        Busy = true;
        if (_shown == null)
        {
            var saved = _api.Saved();
            try
            {
                Show(await _load(saved, cts.Token), saved.SavedAt);
            }
            catch (Exception e) when (e is NotSaved or ApiError) { }   // ещё не сохраняли или формат уже другой
        }
        Status(null, loading: true);
        try
        {
            var data = await _load(_api, cts.Token);
            if (cts.IsCancellationRequested) return;
            Show(data, DateTimeOffset.Now);
            Status(null);
        }
        catch (ApiError e) { if (!cts.IsCancellationRequested) Status(e.Message); }
        catch (OperationCanceledException) { }
        finally { if (_cts == cts) Busy = false; }
    }

    private void Show(T data, DateTimeOffset at)
    {
        _at = at;
        var bytes = Json.Write(data);
        if (_shown != null && bytes.AsSpan().SequenceEqual(_shown)) { Same?.Invoke(); return; }
        _shown = bytes;
        _body.Content = _render(data);
    }

    private void Status(string? error, bool loading = false)
    {
        var time = _at == null ? "" : "обновлено " + Fmt.Time(_at.Value);
        _status.Content = error != null
            ? Ui.Column(2, Ui.Error(error), time == "" ? null : Ui.Text("⚠️ " + time, 12))
            : Ui.Small(loading ? (time == "" ? "Загрузка…" : time + " · обновляю…") : time);
    }
}
