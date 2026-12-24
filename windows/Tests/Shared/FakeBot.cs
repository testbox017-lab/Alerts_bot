using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using BotApp.Core;

namespace BotApp.Tests;

/// <summary>Бот на 127.0.0.1: отвечает тем, что вернёт Answer, и помнит запросы.</summary>
public sealed class FakeBot : IDisposable
{
    private readonly HttpListener _http = new();
    public readonly List<string> Requests = [];
    public Func<string, (int Code, string Body)> Answer = _ => (404, """{"error":"not found"}""");
    public Func<string, byte[]?>? Image;   // ответ картинкой; null — обычный ответ Answer
    public string? LastAuth;
    public string LastBody = "";

    public string Url { get; }
    public BotApi Api(Offline? offline = null, Action? denied = null) => new(new Connection(Url, "token_token"), offline, onDenied: denied);

    public FakeBot()
    {
        var l = new TcpListener(IPAddress.Loopback, 0);
        l.Start();
        var port = ((IPEndPoint)l.LocalEndpoint).Port;
        l.Stop();
        Url = $"http://127.0.0.1:{port}";
        _http.Prefixes.Add(Url + "/");
        _http.Start();
        _ = Task.Run(Loop);
    }

    private async Task Loop()
    {
        while (_http.IsListening)
        {
            HttpListenerContext c;
            try { c = await _http.GetContextAsync(); } catch (Exception) { return; }
            _ = Task.Run(() => Reply(c));   // долгий ответ не держит остальные
        }
    }

    private async Task Reply(HttpListenerContext c)
    {
        var path = c.Request.HttpMethod + " " + c.Request.RawUrl!.Replace("/api/v1", "");
        if (Brand.Query != "") path = path.Replace("?" + Brand.Query, "").Replace("&" + Brand.Query, "");
        // только у изменений: опрос /events идёт сам по себе и стёр бы то, что проверяет тест
        if (c.Request.HttpMethod == "POST")
            using (var r = new StreamReader(c.Request.InputStream)) LastBody = await r.ReadToEndAsync();
        lock (Requests) Requests.Add(path);   // после тела: тест, увидевший запрос, увидит и его
        LastAuth = c.Request.Headers["Authorization"];
        var (code, body) = Answer(path);
        c.Response.StatusCode = code;
        if (code is 301 or 302) c.Response.Headers["Location"] = body;
        var b = Encoding.UTF8.GetBytes(body);
        if (Image?.Invoke(path) is { } image) (b, c.Response.StatusCode) = (image, 200);
        c.Response.ContentLength64 = b.Length;
        await c.Response.OutputStream.WriteAsync(b);
        c.Response.Close();
    }

    public void Dispose() => _http.Close();
}

public sealed class TempDir : IDisposable
{
    public string Path { get; } = Directory.CreateTempSubdirectory("botapp-test").FullName;
    public string File(string name) => System.IO.Path.Combine(Path, name);
    public void Dispose() => Directory.Delete(Path, true);
}
