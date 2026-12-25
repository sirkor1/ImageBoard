using System.Reflection;
using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;

namespace ImageBoard.ArchitectureTests;

internal sealed record ModuleAssembly(
    string Module,
    string Name,
    IReadOnlySet<string> PublicContracts,
    IReadOnlyList<TypeDependency> Dependencies)
{
    public static ModuleAssembly Read(string module, Stream assembly)
    {
        using var pe = new PEReader(assembly, PEStreamOptions.LeaveOpen);
        var metadata = pe.GetMetadataReader();
        var name = metadata.GetString(metadata.GetAssemblyDefinition().Name);
        var contractPrefix = $"ImageBoard.Modules.{module}.Contracts.";
        var contracts = new HashSet<string>(StringComparer.Ordinal);
        foreach (var handle in metadata.TypeDefinitions)
        {
            var typeName = GetDefinitionName(metadata, handle);
            if (typeName.StartsWith(contractPrefix, StringComparison.Ordinal) && IsPublic(metadata, handle))
            {
                contracts.Add(typeName);
            }
        }

        var dependencies = new List<TypeDependency>();
        foreach (var handle in metadata.TypeReferences)
        {
            if (ReadDependency(metadata, handle) is { } dependency)
            {
                dependencies.Add(dependency);
            }
        }

        return new(module, name, contracts, dependencies);
    }

    private static TypeDependency? ReadDependency(MetadataReader metadata, TypeReferenceHandle handle)
    {
        var type = metadata.GetTypeReference(handle);
        var name = metadata.GetString(type.Name);
        return type.ResolutionScope.Kind switch
        {
            HandleKind.AssemblyReference => new TypeDependency(
                metadata.GetString(metadata.GetAssemblyReference((AssemblyReferenceHandle)type.ResolutionScope).Name),
                Qualify(metadata.GetString(type.Namespace), name)),
            HandleKind.TypeReference when ReadDependency(metadata, (TypeReferenceHandle)type.ResolutionScope) is { } parent =>
                parent with { TypeName = $"{parent.TypeName}+{name}" },
            _ => null
        };
    }

    private static string GetDefinitionName(MetadataReader metadata, TypeDefinitionHandle handle)
    {
        var type = metadata.GetTypeDefinition(handle);
        var name = metadata.GetString(type.Name);
        var parent = type.GetDeclaringType();
        return parent.IsNil
            ? Qualify(metadata.GetString(type.Namespace), name)
            : $"{GetDefinitionName(metadata, parent)}+{name}";
    }

    private static bool IsPublic(MetadataReader metadata, TypeDefinitionHandle handle)
    {
        var type = metadata.GetTypeDefinition(handle);
        var visibility = type.Attributes & TypeAttributes.VisibilityMask;
        return visibility == TypeAttributes.Public
            || (visibility == TypeAttributes.NestedPublic && IsPublic(metadata, type.GetDeclaringType()));
    }

    private static string Qualify(string typeNamespace, string name) =>
        typeNamespace.Length == 0 ? name : $"{typeNamespace}.{name}";
}

internal sealed record TypeDependency(string AssemblyName, string TypeName);
