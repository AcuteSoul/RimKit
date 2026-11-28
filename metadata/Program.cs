using System.Reflection;
using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;

using var file = File.OpenRead(args[0]);
using var pe = new PEReader(file);
MetadataReader metadata = pe.GetMetadataReader();
var names = new TypeNames();
var matches = 0;
foreach (TypeDefinitionHandle handle in metadata.TypeDefinitions)
{
    if (names.GetTypeFromDefinition(metadata, handle, 0) != args[1])
        continue;

    foreach (MethodDefinitionHandle methodHandle in metadata.GetTypeDefinition(handle).GetMethods())
    {
        MethodDefinition method = metadata.GetMethodDefinition(methodHandle);
        if (metadata.GetString(method.Name) != args[2])
            continue;

        MethodSignature<string> signature = method.DecodeSignature(names, (object?)null);
        var parameters = signature.ParameterTypes.ToArray();
        var parameterNames = new string[parameters.Length];
        foreach (ParameterHandle parameterHandle in method.GetParameters())
        {
            Parameter parameter = metadata.GetParameter(parameterHandle);
            if (parameter.SequenceNumber == 0)
                continue; // Metadata can also describe the return slot.

            int index = parameter.SequenceNumber - 1;
            parameterNames[index] = metadata.GetString(parameter.Name);
            if (parameters[index].EndsWith('&'))
            {
                string modifier = (parameter.Attributes & (ParameterAttributes.In | ParameterAttributes.Out)) switch
                {
                    ParameterAttributes.In => "in",
                    ParameterAttributes.Out => "out",
                    _ => "ref",
                };
                parameters[index] = $"{modifier} {parameters[index][..^1]}";
            }
        }
        if (args.Length > 3 && !parameters.SequenceEqual(args.Skip(4), StringComparer.Ordinal))
            continue;

        string access = (method.Attributes & MethodAttributes.MemberAccessMask) switch
        {
            MethodAttributes.Private => "private",
            MethodAttributes.Public => "public",
            MethodAttributes.Family => "protected",
            MethodAttributes.Assembly => "internal",
            MethodAttributes.FamORAssem => "protected internal",
            MethodAttributes.FamANDAssem => "private protected",
            _ => "privatescope",
        };
        string storage = method.Attributes.HasFlag(MethodAttributes.Static) ? "static " : "";
        string generic = signature.GenericParameterCount == 0 ? "" : $"`{signature.GenericParameterCount}";
        string declarations = string.Join(", ", parameters.Zip(parameterNames, (type, name) =>
            string.IsNullOrEmpty(name) ? type : $"{type} {name}"));
        Console.WriteLine($"{access} {storage}{signature.ReturnType} {args[1]}.{args[2]}{generic}({declarations})");
        matches++;
    }
    break;
}
return matches == 0 ? 1 : 0;

sealed class TypeNames : ISignatureTypeProvider<string, object?>
{
    public string GetTypeFromDefinition(MetadataReader reader, TypeDefinitionHandle handle, byte kind)
    {
        TypeDefinition definition = reader.GetTypeDefinition(handle);
        string name = reader.GetString(definition.Name);
        return definition.IsNested
            ? GetTypeFromDefinition(reader, definition.GetDeclaringType(), kind) + "+" + name
            : Qualify(reader.GetString(definition.Namespace), name);
    }

    public string GetTypeFromReference(MetadataReader reader, TypeReferenceHandle handle, byte kind)
    {
        TypeReference reference = reader.GetTypeReference(handle);
        string name = reader.GetString(reference.Name);
        return reference.ResolutionScope.Kind == HandleKind.TypeReference
            ? GetTypeFromReference(reader, (TypeReferenceHandle)reference.ResolutionScope, kind) + "+" + name
            : Qualify(reader.GetString(reference.Namespace), name);
    }

    public string GetTypeFromSpecification(MetadataReader reader, object? context, TypeSpecificationHandle handle, byte kind) =>
        reader.GetTypeSpecification(handle).DecodeSignature(this, context);

    public string GetPrimitiveType(PrimitiveTypeCode code) => $"System.{code}";
    public string GetByReferenceType(string type) => type + "&";
    public string GetPointerType(string type) => type + "*";
    public string GetSZArrayType(string type) => type + "[]";
    public string GetArrayType(string type, ArrayShape shape) =>
        type + (shape.Rank == 1 ? "[*]" : "[" + new string(',', shape.Rank - 1) + "]");
    public string GetModifiedType(string modifier, string type, bool required) => type;
    public string GetPinnedType(string type) => type;
    public string GetGenericTypeParameter(object? context, int index) => $"!{index}";
    public string GetGenericMethodParameter(object? context, int index) => $"!!{index}";
    public string GetGenericInstantiation(string type, System.Collections.Immutable.ImmutableArray<string> arguments) =>
        $"{type}<{string.Join(", ", arguments)}>";
    public string GetFunctionPointerType(MethodSignature<string> signature) =>
        $"method {signature.ReturnType} *({string.Join(", ", signature.ParameterTypes)})";

    private static string Qualify(string ns, string name) => ns.Length == 0 ? name : ns + "." + name;
}
