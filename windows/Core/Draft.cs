namespace BotApp.Core;

/// <summary>Выбранное место; Hromada "" — весь район, Raion "" — громада без района.</summary>
public record Place(string Raion, string Hromada = "")
{
    /// <summary>«Ніжинський район», «Бахмацька громада» — как показывает бот.</summary>
    public string Title => (Hromada == "" ? Raion : Hromada).Replace(" територіальна громада", " громада");
}

/// <summary>Черновик настроек чата: правится на экране, а в бот уходят только изменённые поля.</summary>
public class Draft(ChatSettings s)
{
    public List<string> Oblasts { get; } = [.. s.Oblasts ?? []];

    /// <summary>Поставщик → очереди. Порядок важен: первый — главный.</summary>
    public List<(string Src, List<string> Queues)> Power { get; } = (s.Power ?? []).Select(p => (p.Key, p.Value.ToList())).ToList();
    public int Remind { get; set; } = s.Remind;
    public int RemindUp { get; set; } = s.RemindUp;
    public string? Summary { get; set; } = s.Summary;
    public string? Quiet { get; set; } = s.Quiet;
    public HashSet<string> Mute { get; } = [.. s.Mute ?? []];
    public Dictionary<string, List<Place>> Raions { get; } = Places(s);

    /// <summary>Фильтр, введённый в боте текстом (/raion): здесь его можно только убрать.</summary>
    public List<string> Typed { get; } = [.. s.RaionTyped ?? []];

    private static Dictionary<string, List<Place>> Places(ChatSettings s) =>
        (s.Raions ?? []).ToDictionary(r => r.Key, r => r.Value.Select(p => new Place(p[0], p[1])).ToList());

    public List<Place> RaionsOf(string oblast) => Raions.GetValueOrDefault(oblast) ?? [];

    /// <summary>Отметить или снять место. Весь район заменяет свои громады.</summary>
    public void Toggle(string oblast, Place p)
    {
        var sel = RaionsOf(oblast).ToList();
        if (!sel.Remove(p))
        {
            if (p.Hromada == "") sel.RemoveAll(x => x.Raion == p.Raion);
            sel.Add(p);
        }
        Raions[oblast] = sel;
    }

    /// <summary>Поставщик без единой очереди: такое бот не примет.</summary>
    public string? Unfinished => Power.FirstOrDefault(p => p.Queues.Count == 0).Src;

    /// <summary>Что изменилось: поля POST /settings и их названия для вопроса.</summary>
    public (Dictionary<string, object?> Body, List<string> Names) Changes()
    {
        var body = new Dictionary<string, object?>();
        var names = new List<string>();
        void Put(bool changed, string key, object? value, string name)
        {
            if (!changed) return;
            body[key] = value;
            if (!names.Contains(name)) names.Add(name);
        }
        Put(!Oblasts.SequenceEqual(s.Oblasts ?? []), "oblasts", Oblasts, "области тревог");
        var was = (s.Power ?? []).ToList();
        Put(Power.Count != was.Count || Power.Where((p, i) => p.Src != was[i].Key || !p.Queues.ToHashSet().SetEquals(was[i].Value)).Any(),
            "power", Power.ToDictionary(p => p.Src, p => p.Queues), "графики света");
        Put(Remind != s.Remind, "remind", Remind, "напоминание об отключении");
        Put(RemindUp != s.RemindUp, "remind_up", RemindUp, "напоминание о включении");
        Put(Summary != s.Summary, "summary", Summary, "утренняя сводка");
        Put(Quiet != s.Quiet, "quiet", Quiet, "тихие часы");
        Put(!Mute.SetEquals(s.Mute ?? []), "mute", Mute.Order().ToList(), "типы тревог");
        var old = Places(s);
        var raions = Oblasts.Where(o => !RaionsOf(o).ToHashSet().SetEquals(old.GetValueOrDefault(o) ?? []))
            .ToDictionary(o => o, o => RaionsOf(o).Select(p => new[] { p.Raion, p.Hromada }).ToList());
        Put(raions.Count > 0, "raions", raions, "районы и громады");
        Put(Typed.Count != (s.RaionTyped ?? []).Count, "raion_typed", Typed, "районы и громады");
        return (body, names);
    }
}
