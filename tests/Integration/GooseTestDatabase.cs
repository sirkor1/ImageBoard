using System.Diagnostics;
using System.Text;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

internal static class GooseTestDatabase
{
    public static async Task MigrateAsync(string connectionString)
    {
        var (exitCode, output) = await RunAsync(connectionString);
        Assert.True(exitCode == 0, output);
    }

    internal static string FindRepositoryRoot()
    {
        var root = new DirectoryInfo(AppContext.BaseDirectory);
        while (!File.Exists(Path.Combine(root.FullName, "ImageBoard.slnx")))
        {
            root = root.Parent ?? throw new DirectoryNotFoundException("Не найден корень ImageBoard.");
        }

        return root.FullName;
    }

    public static async Task<(int ExitCode, string Output)> RunAsync(
        string connectionString, string? localApiPassword = null, string phase = "all", string? sqlRoot = null)
    {
        var root = FindRepositoryRoot();
        var connection = new NpgsqlConnectionStringBuilder(connectionString);
        var command = new ProcessStartInfo("go")
        {
            WorkingDirectory = Path.Combine(root, "database", "migrator"),
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
            UseShellExecute = false
        };
        foreach (var argument in new[] { "run", ".", "-phase", phase, "-root", sqlRoot ?? root })
        {
            command.ArgumentList.Add(argument);
        }

        command.Environment.Remove("IMAGEBOARD_MIGRATOR_DSN");
        command.Environment["PGHOST"] = connection.Host;
        command.Environment["PGPORT"] = connection.Port.ToString(System.Globalization.CultureInfo.InvariantCulture);
        command.Environment["PGDATABASE"] = connection.Database;
        command.Environment["PGUSER"] = connection.Username;
        command.Environment["PGPASSWORD"] = connection.Password;
        command.Environment["PGSSLMODE"] = "disable";
        command.Environment["IMAGEBOARD_LOCAL_API_PASSWORD"] = localApiPassword ?? string.Empty;

        using var process = Process.Start(command) ?? throw new InvalidOperationException("Не удалось запустить мигратор.");
        var stdout = process.StandardOutput.ReadToEndAsync();
        var stderr = process.StandardError.ReadToEndAsync();
        using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(3));
        try
        {
            await process.WaitForExitAsync(timeout.Token);
        }
        finally
        {
            if (!process.HasExited)
            {
                process.Kill(entireProcessTree: true);
                await process.WaitForExitAsync();
            }
        }

        return (process.ExitCode, (await stdout) + (await stderr));
    }
}
