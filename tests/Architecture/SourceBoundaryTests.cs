using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Xunit;

namespace ImageBoard.ArchitectureTests;

public sealed class SourceBoundaryTests
{
    [Fact]
    public void ProductSourcesRespectLayers()
    {
        var root = new DirectoryInfo(AppContext.BaseDirectory);
        while (!File.Exists(Path.Combine(root.FullName, "ImageBoard.slnx")))
            root = root.Parent ?? throw new DirectoryNotFoundException("ImageBoard.slnx");

        var sources = Directory.EnumerateFiles(Path.Combine(root.FullName, "src", "Modules"), "*.cs",
                SearchOption.AllDirectories)
            .Where(file => !file.Split(Path.DirectorySeparatorChar).Any(p => p is "obj" or "bin"))
            .Select(file => CSharpSyntaxTree.ParseText(File.ReadAllText(file), path: Path.GetFileName(file)))
            .ToArray();
        Assert.NotEmpty(sources);
        var violations = Violations(sources).Distinct().ToArray();
        Assert.True(violations.Length == 0, string.Join(Environment.NewLine, violations));
    }

    [Theory]
    [InlineData("Domain", false, false)]
    [InlineData("Domain", true, false)]
    [InlineData("Persistence", false, true)]
    [InlineData("Persistence", true, true)]
    public void SourceCheckSeesInlinedConstantsAndAliases(string layer, bool alias, bool rejected)
    {
        var limits = $"Demo.{layer}.Limits";
        var access = alias ? "L" : limits;
        var source = CSharpSyntaxTree.ParseText($$"""
            {{(alias ? $"using L = {limits};" : "")}}
            namespace Demo.{{layer}} { internal static class Limits { internal const int Length = 42; } }
            namespace Demo.Features
            {
                internal class WriteRequest { public const int Limit = {{access}}.Length; }
                internal class ItemsController { public int Get() => {{access}}.Length; }
            }
            """);
        var violations = Violations([source]).ToArray();
        Assert.Equal(rejected, violations.Any(v => v.Contains("WriteRequest")));
        Assert.Equal(rejected, violations.Any(v => v.Contains("ItemsController")));
    }

    [Theory]
    [InlineData("object Get() => Microsoft.EntityFrameworkCore.EF.Functions;")]
    [InlineData("global::Microsoft.EntityFrameworkCore.DbSet<object> Items;")]
    public void RejectsFullyQualifiedEfAccessWithoutAnImport(string member)
    {
        var source = CSharpSyntaxTree.ParseText($"class ItemsController {{ {member} }}");
        Assert.Contains(Violations([source]), v => v.Contains("ItemsController"));
    }

    [Theory]
    [InlineData("CreateRequest", true)]
    [InlineData("CreatedResponse", true)]
    [InlineData("CreateInput", false)]
    public void ChecksServiceSignaturesWithoutRelyingOnFileNames(string model, bool rejected)
    {
        var dto = CSharpSyntaxTree.ParseText($"namespace Demo; public record {model}(int Id);", path: "Anything.cs");
        var service = CSharpSyntaxTree.ParseText($$"""
            using Payload = Demo.{{model}};
            namespace Demo;
            public interface IWriter { void Save(Payload value); }
            """, path: "Another.cs");
        Assert.Equal(rejected, Violations([dto, service]).Any(v => v.Contains("IWriter")));
    }

    private static bool IsHttp(string name) => name.EndsWith("Controller", StringComparison.Ordinal) || IsDto(name);

    private static bool IsDto(string name) => name.EndsWith("Request", StringComparison.Ordinal)
        || name.EndsWith("Response", StringComparison.Ordinal);

    // Исходники одного модуля и его соседей доступны вместе, в том числе внутренние типы и const.
    private static IEnumerable<string> Violations(SyntaxTree[] trees)
    {
        var compilation = CSharpCompilation.Create("Modules", trees,
            [MetadataReference.CreateFromFile(typeof(object).Assembly.Location)]);
        foreach (var tree in trees)
        {
            var model = compilation.GetSemanticModel(tree);
            var root = tree.GetRoot();
            foreach (var type in root.DescendantNodes().OfType<TypeDeclarationSyntax>())
            {
                var name = type.Identifier.ValueText;
                if (!IsHttp(name))
                {
                    foreach (var reference in type.DescendantNodes().OfType<SimpleNameSyntax>())
                    {
                        if (model.GetSymbolInfo(reference).Symbol is INamedTypeSymbol target &&
                            target.Locations.Any(l => l.IsInSource) && IsDto(target.Name))
                            yield return $"{name} → {target.ToDisplayString()}";
                    }
                    continue;
                }
                if (tree.FilePath.Length > 0 && name + ".cs" != tree.FilePath)
                    yield return $"{name} → {tree.FilePath}";
                foreach (var import in root.DescendantNodes().OfType<UsingDirectiveSyntax>())
                {
                    if (IsStorageName(import.Name))
                        yield return $"{name} → {import.Name}";
                }
                foreach (var identifier in type.DescendantNodes().OfType<SimpleNameSyntax>())
                {
                    var symbol = model.GetSymbolInfo(identifier).Symbol;
                    if (symbol is not null && IsStorage(symbol.ContainingNamespace?.ToDisplayString()))
                        yield return $"{name} → {symbol.ToDisplayString()}";
                    // Без ссылки на сборку EF полное имя может не разрешиться в символ.
                    if (identifier.Identifier.ValueText == "EntityFrameworkCore" && IsStorageName(identifier.Parent))
                        yield return $"{name} → {identifier.Parent}";
                    if (identifier.Identifier.ValueText.EndsWith("DbContext", StringComparison.Ordinal))
                        yield return $"{name} → {identifier}";
                }
            }
        }
    }

    private static bool IsStorageName(SyntaxNode? node) =>
        node != null && IsStorage(string.Concat(node.DescendantTokens().Select(t => t.ValueText))
            .Replace("global::", "", StringComparison.Ordinal));

    private static bool IsStorage(string? name) =>
        name?.Split('.').Contains("Persistence") == true ||
        name == "Microsoft.EntityFrameworkCore" ||
        name?.StartsWith("Microsoft.EntityFrameworkCore.", StringComparison.Ordinal) == true;
}
