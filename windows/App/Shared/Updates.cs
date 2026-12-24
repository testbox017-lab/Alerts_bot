using BotApp.Core;
using Velopack;
using Velopack.Sources;

namespace BotApp.Win;

/// <summary>Обновление из постоянного выпуска win-latest на GitHub (без api.github.com: там лимит запросов).</summary>
public class Updates
{
    public const string Source = Brand.Repo + "/releases/download/win-latest/";

    private readonly UpdateManager _manager;

    /// <param name="source">Другой адрес — только для проверки обновления в CI.</param>
    public Updates(string source = Source) => _manager = new(new SimpleWebSource(source));

    public UpdateInfo? Found { get; private set; }
    public DateTimeOffset? CheckedAt { get; private set; }

    /// <summary>Сколько скачается: только изменения, если от этой версии до новой они есть, иначе весь пакет.</summary>
    public long DownloadSize
    {
        get
        {
            if (Found is not { } f) return 0;
            var changes = f.DeltasToTarget.Sum(d => d.Size);
            return changes > 0 && changes < f.TargetFullRelease.Size ? changes : f.TargetFullRelease.Size;
        }
    }

    public bool Installed => _manager.IsInstalled;

    /// <summary>Есть ли новая версия. Сеть может не ответить — исключение.</summary>
    public async Task<bool> Check()
    {
        if (!Installed) return false;
        Found = await _manager.CheckForUpdatesAsync();
        CheckedAt = DateTimeOffset.Now;
        return Found != null;
    }

    /// <summary>Сколько скачано, %, или null — сейчас ничего не ставится. Живёт дольше экрана «Настройки».</summary>
    public int? Progress { get; private set; }

    /// <summary>Progress поменялся (не из потока окна).</summary>
    public event Action? Changed;

    /// <summary>Скачать (контрольную сумму сверяет Velopack), закрыть приложение, поставить и открыть снова.</summary>
    public async Task Install(Action beforeExit)
    {
        if (Progress != null) return;
        var info = Found ?? throw new InvalidOperationException("Нет обновления");
        Set(0);
        try
        {
            await _manager.DownloadUpdatesAsync(info, p => Set(p));
            beforeExit();
            _manager.ApplyUpdatesAndRestart(info.TargetFullRelease);
        }
        finally { Set(null); }
    }

    private void Set(int? progress)
    {
        Progress = progress;
        Changed?.Invoke();
    }
}
