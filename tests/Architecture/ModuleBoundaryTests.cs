using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Xunit;

namespace ImageBoard.ArchitectureTests;

public sealed class ModuleBoundaryTests
{
    private const string PostsSource = """
        [assembly: System.Runtime.CompilerServices.InternalsVisibleTo("Feed")]

        namespace ImageBoard.Modules.Posts.Contracts
        {
            public sealed class PostSummary;
            internal sealed class InternalPostSummary;
        }

        namespace ImageBoard.Modules.Posts.Features
        {
            public sealed class PostQueryHandler;
        }

        namespace ImageBoard.Modules.Posts.Persistence
        {
            public sealed class PostEntity;
            public sealed class PostsDbContext;
        }
        """;

    [Fact]
    public void ProductModulesRespectDependencyBoundaries()
    {
        var listPath = Path.Combine(AppContext.BaseDirectory, "ModuleAssemblies.txt");
        var assemblies = File.ReadLines(listPath).Select(entry =>
        {
            var parts = entry.Split('|', 2);
            var module = parts[0].Split(['/', '\\'], 2)[0];
            using var assembly = File.OpenRead(parts[1]);
            return ModuleAssembly.Read(module, assembly);
        }).ToArray();

        var violations = ModuleBoundaries.FindViolations(assemblies);

        Assert.True(violations.Count == 0, string.Join(Environment.NewLine, violations));
        var missing = MissingIdentityContracts(assemblies);
        Assert.True(missing.Length == 0, string.Join(Environment.NewLine, missing));
        var communityDependencies = assemblies.Where(assembly => assembly.Module == "Communities")
            .SelectMany(assembly => assembly.Dependencies);
        Assert.Contains(communityDependencies, dependency =>
            dependency.TypeName == "ImageBoard.Modules.Identity.Contracts.ICurrentUser");
        var postDependencies = assemblies.Where(assembly => assembly.Module == "Posts")
            .SelectMany(assembly => assembly.Dependencies).Select(dependency => dependency.TypeName).ToArray();
        Assert.Contains("ImageBoard.Modules.Identity.Contracts.ICurrentUser", postDependencies);
        Assert.Contains("ImageBoard.Modules.Communities.Contracts.ICommunityPermissions", postDependencies);
        Assert.Contains("ImageBoard.Modules.Communities.Contracts.IPublicCommunities", postDependencies);
        Assert.Contains("ImageBoard.Modules.Users.Contracts.IPublicProfiles", postDependencies);
        var feedDependencies = assemblies.Where(assembly => assembly.Module == "Feed")
            .SelectMany(assembly => assembly.Dependencies);
        Assert.Contains(feedDependencies, dependency =>
            dependency.TypeName == "ImageBoard.Modules.Users.Contracts.IIgnoredTags");
        Assert.Contains(feedDependencies, dependency =>
            dependency.TypeName == "ImageBoard.Modules.Identity.Contracts.ICurrentUser");
        Assert.Contains(feedDependencies, dependency =>
            dependency.TypeName == "ImageBoard.Modules.Posts.Contracts.IPublicPosts");
        Assert.Contains(feedDependencies, dependency =>
            dependency.TypeName == "ImageBoard.Modules.Voting.Contracts.IPostScores");
        var commentDependencies = assemblies.Where(assembly => assembly.Module == "Comments")
            .SelectMany(assembly => assembly.Dependencies).Select(dependency => dependency.TypeName).ToArray();
        Assert.Contains("ImageBoard.Modules.Identity.Contracts.ICurrentUser", commentDependencies);
        Assert.Contains("ImageBoard.Modules.Posts.Contracts.IPublicPosts", commentDependencies);
        Assert.Contains("ImageBoard.Modules.Users.Contracts.IPublicProfiles", commentDependencies);
        var votingDependencies = assemblies.Where(assembly => assembly.Module == "Voting")
            .SelectMany(assembly => assembly.Dependencies).Select(dependency => dependency.TypeName).ToArray();
        Assert.Contains("ImageBoard.Modules.Identity.Contracts.ICurrentUser", votingDependencies);
        Assert.Contains("ImageBoard.Modules.Posts.Contracts.IPublicPosts", votingDependencies);
        Assert.Contains("ImageBoard.Modules.Comments.Contracts.IPublicComments", votingDependencies);
        var historyDependencies = assemblies.Where(assembly => assembly.Module == "ReadingHistory")
            .SelectMany(assembly => assembly.Dependencies).Select(dependency => dependency.TypeName).ToArray();
        Assert.Contains("ImageBoard.Modules.Identity.Contracts.ICurrentUser", historyDependencies);
        Assert.Contains("ImageBoard.Modules.Posts.Contracts.IPublicPosts", historyDependencies);
        Assert.Contains(feedDependencies, dependency =>
            dependency.TypeName == "ImageBoard.Modules.ReadingHistory.Contracts.ISeenPosts");
        Assert.Contains("ImageBoard.Modules.ReadingHistory.Contracts.IPostEngagements", commentDependencies);
        Assert.Contains("ImageBoard.Modules.ReadingHistory.Contracts.IPostEngagements", votingDependencies);
        var reportDependencies = assemblies.Where(assembly => assembly.Module == "Moderation")
            .SelectMany(assembly => assembly.Dependencies).Select(dependency => dependency.TypeName).ToArray();
        Assert.Contains("ImageBoard.Modules.Identity.Contracts.ICurrentUser", reportDependencies);
        Assert.Contains("ImageBoard.Modules.Posts.Contracts.IPublicPosts", reportDependencies);
        Assert.Contains("ImageBoard.Modules.Comments.Contracts.IPublicComments", reportDependencies);
        Assert.Contains("ImageBoard.Modules.Comments.Contracts.ICommentModeration", reportDependencies);
        Assert.Contains("ImageBoard.Modules.Posts.Contracts.IPostModeration", reportDependencies);
        Assert.Contains("ImageBoard.Modules.Communities.Contracts.ICommunityModeration", reportDependencies);
    }

    private static string[] MissingIdentityContracts(ModuleAssembly[] assemblies)
    {
        var identity = assemblies.Where(a => a.Module == "Identity").ToDictionary(a => a.Name);
        var used = assemblies.Where(a => a.Module == "Users").SelectMany(a => a.Dependencies)
            .Where(d => identity.TryGetValue(d.AssemblyName, out var owner) && owner.PublicContracts.Contains(d.TypeName))
            .Select(d => d.TypeName).ToHashSet(StringComparer.Ordinal);
        return new[] { "ICurrentUser", "IAccountDirectory" }
            .Select(name => $"ImageBoard.Modules.Identity.Contracts.{name}")
            .Where(type => !used.Contains(type))
            .Select(type => $"Users → {type}").ToArray();
    }

    [Theory]
    [InlineData("ICurrentUser", "IAccountDirectory")]
    [InlineData("IAccountDirectory", "ICurrentUser")]
    public void MissingUsersDependencyNamesModuleAndTarget(string present, string absent)
    {
        var identity = Compile("Identity", """
            namespace ImageBoard.Modules.Identity.Contracts;
            public interface ICurrentUser { }
            public interface IAccountDirectory { }
            """);
        var users = Compile("Users", ConsumerOf($"Identity.Contracts.{present}"), identity);
        var missing = MissingIdentityContracts([Read("Identity", identity), Read("Users", users)]);
        Assert.Equal($"Users → ImageBoard.Modules.Identity.Contracts.{absent}", Assert.Single(missing));
    }

    [Fact]
    public void UsersCannotDependOnIdentityImplementation()
    {
        var identity = Compile("Identity", """
            namespace ImageBoard.Modules.Identity.Features;
            public sealed class AccountDirectory;
            """);
        var users = Compile("Users", ConsumerOf("Identity.Features.AccountDirectory"), identity);
        var violations = ModuleBoundaries.FindViolations([Read("Identity", identity), Read("Users", users)]);
        var violation = Assert.Single(violations);
        Assert.Contains("Users (Users)", violation);
        Assert.Contains("ImageBoard.Modules.Identity.Features.AccountDirectory", violation);
    }

    [Fact]
    public void PublicContractOfAnotherModuleIsAllowed()
    {
        var posts = Compile("Posts", PostsSource);
        var feed = Compile("Feed", ConsumerOf("Posts.Contracts.PostSummary"), posts);

        var violations = ModuleBoundaries.FindViolations([Read("Posts", posts), Read("Feed", feed)]);

        Assert.Empty(violations);
    }

    [Theory]
    [InlineData("Posts.Features.PostQueryHandler")]
    [InlineData("Posts.Persistence.PostEntity")]
    [InlineData("Posts.Persistence.PostsDbContext")]
    [InlineData("Posts.Contracts.InternalPostSummary")]
    public void CrossModuleUseOfNonContractTypeIsRejected(string targetType)
    {
        var posts = Compile("Posts", PostsSource);
        var feed = Compile("Feed", ConsumerOf(targetType), posts);

        var violations = ModuleBoundaries.FindViolations([Read("Posts", posts), Read("Feed", feed)]);

        Assert.Equal($"Feed (Feed) depends on Posts (Posts) through ImageBoard.Modules.{targetType}, " +
            "which is outside the module's public contracts.", Assert.Single(violations));
    }

    [Fact]
    public void CycleAcrossPublicContractsIsRejected()
    {
        var postsContracts = Compile("Posts.Contracts", """
            namespace ImageBoard.Modules.Posts.Contracts;
            public sealed class PostSummary;
            """);
        var feedContracts = Compile("Feed.Contracts", """
            namespace ImageBoard.Modules.Feed.Contracts;
            public sealed class FeedSummary;
            """);
        var feed = Compile("Feed", ConsumerOf("Posts.Contracts.PostSummary"), postsContracts);
        var posts = Compile("Posts", ConsumerOf("Feed.Contracts.FeedSummary"), feedContracts);

        var violations = ModuleBoundaries.FindViolations([
            Read("Posts", postsContracts), Read("Feed", feedContracts), Read("Feed", feed), Read("Posts", posts)]);

        Assert.Equal("Module dependency cycle: Feed -> Posts -> Feed.", Assert.Single(violations));
    }

    private static string ConsumerOf(string type) => $$"""
        public sealed class Consumer
        {
            internal ImageBoard.Modules.{{type}}? Read() => null;
        }
        """;

    private static byte[] Compile(string assembly, string source, params byte[][] references)
    {
        var metadata = references.Select(reference => MetadataReference.CreateFromImage(reference))
            .Prepend(MetadataReference.CreateFromFile(typeof(object).Assembly.Location));
        var compilation = CSharpCompilation.Create(assembly, [CSharpSyntaxTree.ParseText(source)], metadata,
            new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, nullableContextOptions: NullableContextOptions.Enable));

        using var output = new MemoryStream();
        var result = compilation.Emit(output);
        Assert.True(result.Success, string.Join(Environment.NewLine, result.Diagnostics));
        return output.ToArray();
    }

    private static ModuleAssembly Read(string module, byte[] bytes)
    {
        using var assembly = new MemoryStream(bytes, writable: false);
        return ModuleAssembly.Read(module, assembly);
    }
}
