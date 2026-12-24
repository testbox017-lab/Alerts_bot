using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace BotApp.Core;

/// <summary>Ответа на этот запрос на ПК ещё нет.</summary>
public class NotSaved : Exception;

public record SavedReply(byte[] Body, DateTimeOffset At);

/// <summary>Последние удачные ответы бота на диске: экран сразу показывает их при открытии и остаётся с ними без связи.
/// Имена файлов зависят от токена: после нового подключения чужие данные не всплывут.</summary>
public class Offline(string dir, string account)
{
    private const int MaxFiles = 80;
    private static readonly TimeSpan MaxAge = TimeSpan.FromDays(7);
    private static readonly Lock Gate = new();
    private static int _epoch;
    private readonly int _born = _epoch;

    private string FileOf(string path) =>
        Path.Combine(dir, Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(account + "\n" + path))));

    public void Put(string path, byte[] body)
    {
        lock (Gate)
        {
            if (_born != _epoch) return;   // ответ пришёл уже после выхода — на диске он не остаётся
            try
            {
                Directory.CreateDirectory(dir);
                Files.WriteAtomic(FileOf(path), body);
                foreach (var f in new DirectoryInfo(dir).GetFiles().OrderByDescending(f => f.LastWriteTimeUtc).Skip(MaxFiles))
                    f.Delete();
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        }
    }

    public SavedReply Get(string path)
    {
        lock (Gate)
        {
            var f = new FileInfo(FileOf(path));
            if (!f.Exists || DateTime.UtcNow - f.LastWriteTimeUtc > MaxAge) throw new NotSaved();
            try { return new SavedReply(File.ReadAllBytes(f.FullName), f.LastWriteTimeUtc); }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException) { throw new NotSaved(); }
        }
    }

    /// <summary>Выход или новое подключение: стереть всё сохранённое.</summary>
    public static void Wipe(string dir)
    {
        lock (Gate)
        {
            _epoch++;
            try { if (Directory.Exists(dir)) Directory.Delete(dir, recursive: true); }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        }
    }
}

public static class Files
{
    /// <summary>Через временный файл: оборвётся запись — прежний файл цел.</summary>
    public static void WriteAtomic(string path, byte[] body)
    {
        var tmp = path + ".tmp";
        using (var f = File.Create(tmp))
        {
            f.Write(body);
            f.Flush(flushToDisk: true);   // иначе после отключения питания файл может остаться с нулями внутри
        }
        File.Move(tmp, path, overwrite: true);
    }

    /// <summary>Прочитать свой файл или null. Занят (антивирус, копирование) — подождать: следующая запись стёрла бы его
    /// пустым. Испорчен — отложить копию .bad.</summary>
    public static T? ReadJson<T>(string path) where T : class
    {
        for (var i = 1; ; i++)
        {
            try { return Json.Read<T>(File.ReadAllBytes(path)); }
            catch (Exception e) when (e is FileNotFoundException or DirectoryNotFoundException) { return null; }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException)
            {
                if (i == 10) return null;
                Thread.Sleep(100);
            }
            catch (JsonException)
            {
                try { File.Copy(path, path + ".bad", overwrite: true); }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
                return null;
            }
        }
    }
}
