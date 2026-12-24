using System.IO;
using System.Security.Cryptography;
using System.Text;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Настройки на этом ПК. Токен зашифрован ключом пользователя Windows (DPAPI): на другом ПК и под другим
/// пользователем файл бесполезен.</summary>
public class Settings
{
    public string? Url { get; set; }
    public string? TokenEnc { get; set; }
    public long? LastEvent { get; set; }
    public HashSet<string> CatsOff { get; set; } = [];   // меняется целиком: читает и другой поток
    public DateTimeOffset? PauseUntil { get; set; }
    public Dictionary<string, string> Sounds { get; set; } = [];   // вид → звук; меняется целиком
    public bool Sticky { get; set; } = true;   // важные тревоги не гаснут, пока их не закроют
    public bool CanEdit { get; set; }          // токен позволяет изменения, а не только просмотр
    public bool? Hello { get; set; }           // Windows Hello перед изменениями; null — если он на ПК настроен
    public Dictionary<string, string> Choices { get; set; } = [];   // что выбрано на экранах (банк, валюта…)
    public bool AppLock { get; set; }          // Windows Hello при открытии окна
    public bool TrayHintShown { get; set; }
    public double[]? Bounds { get; set; }
    public bool Maximized { get; set; }

    private readonly Lock _gate = new();   // пишут и окно, и опрос бота
    private string _path = "";

    public static Settings Load(string dir)
    {
        var path = Path.Combine(dir, "settings.json");
        var s = Files.ReadJson<Settings>(path) ?? new();
        s._path = path;
        return s;
    }

    public void Save()
    {
        try
        {
            lock (_gate)
            {
                Directory.CreateDirectory(Path.GetDirectoryName(_path)!);
                Files.WriteAtomic(_path, Json.Write(this));
            }
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { Log.Write("Настройки не сохранены: " + e.Message); }
    }

    public Connection? Connection()
    {
        if (Url == null || TokenEnc == null) return null;
        try { return new(Url, Unprotect(TokenEnc)); }
        catch (Exception e) when (e is CryptographicException or FormatException) { return null; }
    }

    public void SetConnection(Connection? c)
    {
        Url = c?.Url;
        TokenEnc = c == null ? null : Protect(c.Token);
        LastEvent = null;
        CanEdit = false;
        Save();
    }

    public ToastLook Look(Note n) => new(Sticky, Sounds.GetValueOrDefault(n.Cat, ""));

    public string Choice(string key, string def = "") => Choices.GetValueOrDefault(key, def);

    public void Choose(string key, string value)
    {
        if (Choices.GetValueOrDefault(key) == value) return;
        Choices = new(Choices) { [key] = value };
        Save();
    }

    public bool Paused => PauseUntil > DateTimeOffset.Now;

    public static string Protect(string text) =>
        Convert.ToBase64String(ProtectedData.Protect(Encoding.UTF8.GetBytes(text), null, DataProtectionScope.CurrentUser));

    public static string Unprotect(string data) =>
        Encoding.UTF8.GetString(ProtectedData.Unprotect(Convert.FromBase64String(data), null, DataProtectionScope.CurrentUser));
}
