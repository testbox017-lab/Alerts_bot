namespace BotApp.Core;

/// <summary>Вид сообщения: свой переключатель, звук и фильтр в истории. Alarm — важный: такое уведомление может не гаснуть,
/// пока его не закроют; Clears — сообщает, что тревога с тем же ключом кончилась.</summary>
public record Cat(string Id, string Icon, string Label, bool Alarm = false, bool Clears = false)
{
    public static Cat Of(string? id) => Brand.Cats.FirstOrDefault(c => c.Id == id) ?? Brand.Cats[0];
}

/// <summary>Одно сообщение бота. Id — номер в его ленте, Open — куда ведёт (понимает Screens.For).</summary>
public record Note(long Id, double Ts, string Cat, string Head, string Text = "", string Open = "", string Key = "", bool Silent = false)
{
    public Cat Category => Core.Cat.Of(Cat);

    /// <summary>Метка уведомления Windows: у одной тревоги одна и та же, поэтому «✅» заменяет её. До 64 знаков.</summary>
    public string Tag => Key == "" ? "n" + Id : TagOf(Key);

    public static string TagOf(string key) =>
        "k" + Convert.ToHexStringLower(System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(key)))[..40];

    public static Note From(BotEvent e) =>
        new(e.Id, e.Ts, Core.Cat.Of(e.Cat).Id, e.Head ?? "", e.Text ?? "", e.Open ?? "", e.Key ?? "", e.Silent);
}

/// <summary>История уведомлений на ПК (последние Max), новые сверху.</summary>
public class NoteStore(string path)
{
    private const int Max = 300;
    private readonly Lock _gate = new();
    private List<Note>? _list;

    private List<Note> Load()
    {
        return _list ??= Files.ReadJson<List<Note>>(path) ?? [];
    }

    public List<Note> All { get { lock (_gate) return [.. Load()]; } }

    public Note? Find(long id) { lock (_gate) return Load().FirstOrDefault(n => n.Id == id); }

    /// <summary>Добавить и вернуть только те, которых ещё не было.</summary>
    public List<Note> Add(IEnumerable<Note> notes)
    {
        lock (_gate)
        {
            var list = Load();
            var known = list.Select(n => (n.Id, n.Ts)).ToHashSet();   // не только номер: базу бота могли завести заново
            var fresh = notes.Where(n => known.Add((n.Id, n.Ts))).ToList();
            if (fresh.Count == 0) return fresh;
            _list = list.Concat(fresh).OrderByDescending(n => n.Ts).Take(Max).ToList();
            Save();
            return fresh;
        }
    }

    public void Clear() { lock (_gate) { _list = []; Save(); } }

    private void Save()
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            Files.WriteAtomic(path, Json.Write(_list));
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
    }
}
