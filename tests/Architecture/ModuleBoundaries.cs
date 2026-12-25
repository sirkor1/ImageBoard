namespace ImageBoard.ArchitectureTests;

internal static class ModuleBoundaries
{
    public static IReadOnlyList<string> FindViolations(IReadOnlyCollection<ModuleAssembly> assemblies)
    {
        var byAssembly = assemblies.ToDictionary(assembly => assembly.Name, StringComparer.OrdinalIgnoreCase);
        var graph = assemblies.Select(assembly => assembly.Module).Distinct(StringComparer.Ordinal)
            .ToDictionary(module => module, _ => new SortedSet<string>(StringComparer.Ordinal), StringComparer.Ordinal);
        var violations = new SortedSet<string>(StringComparer.Ordinal);

        foreach (var source in assemblies)
        {
            foreach (var dependency in source.Dependencies)
            {
                if (!byAssembly.TryGetValue(dependency.AssemblyName, out var target) || target.Module == source.Module)
                {
                    continue;
                }

                graph[source.Module].Add(target.Module);
                if (!target.PublicContracts.Contains(dependency.TypeName))
                {
                    violations.Add($"{source.Module} ({source.Name}) depends on {target.Module} ({target.Name}) " +
                        $"through {dependency.TypeName}, which is outside the module's public contracts.");
                }
            }
        }

        var visited = new HashSet<string>(StringComparer.Ordinal);
        var path = new List<string>();
        foreach (var module in graph.Keys.Order(StringComparer.Ordinal))
        {
            Visit(module);
        }

        return [.. violations];

        void Visit(string module)
        {
            var cycleStart = path.IndexOf(module);
            if (cycleStart >= 0)
            {
                var cycle = path.Skip(cycleStart).Append(module);
                violations.Add($"Module dependency cycle: {string.Join(" -> ", cycle)}.");
                return;
            }

            if (!visited.Add(module))
            {
                return;
            }

            path.Add(module);
            foreach (var target in graph[module])
            {
                Visit(target);
            }

            path.RemoveAt(path.Count - 1);
        }
    }
}
