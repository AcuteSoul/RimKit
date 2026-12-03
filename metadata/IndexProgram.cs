using System.Reflection;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using System.Text.Json;

using var file = File.OpenRead(args[0]);
using var pe = new PEReader(file);
var metadata = pe.GetMetadataReader();
var names = new TypeNames();
var types = new List<object>();

foreach (var handle in metadata.TypeDefinitions)
{
    var definition = metadata.GetTypeDefinition(handle);
    if (metadata.GetString(definition.Name) == "<Module>")
        continue;
    var typeName = names.GetTypeFromDefinition(metadata, handle, 0);
    var methods = new List<object>();
    foreach (var methodHandle in definition.GetMethods())
    {
        var method = metadata.GetMethodDefinition(methodHandle);
        var signature = method.DecodeSignature(names, null);
        methods.Add(new {
            name = metadata.GetString(method.Name),
            return_type = signature.ReturnType,
            parameters = signature.ParameterTypes.ToArray(),
            access = MethodAccess(method.Attributes),
            static_member = method.Attributes.HasFlag(MethodAttributes.Static),
            metadata_token = MetadataTokens.GetToken(methodHandle)
        });
    }
    var fields = definition.GetFields().Select(h => {
        var field = metadata.GetFieldDefinition(h);
        return new {
            name = metadata.GetString(field.Name),
            access = FieldAccess(field.Attributes),
            metadata_token = MetadataTokens.GetToken(h)
        };
    }).ToArray();
    var events = definition.GetEvents().Select(h => {
        var @event = metadata.GetEventDefinition(h);
        return new {
            name = metadata.GetString(@event.Name),
            access = @event.GetAccessors().Adder.IsNil
                ? "unknown"
                : MethodAccess(metadata.GetMethodDefinition(@event.GetAccessors().Adder).Attributes),
            metadata_token = MetadataTokens.GetToken(h)
        };
    }).ToArray();
    types.Add(new {
        name = typeName,
        access = Access(definition.Attributes),
        base_type = definition.BaseType.IsNil ? null : names.GetType(metadata, definition.BaseType),
        metadata_token = MetadataTokens.GetToken(handle),
        methods,
        fields,
        events
    });
}

Console.WriteLine(JsonSerializer.Serialize(new {
    assembly = Path.GetFullPath(args[0]),
    types
}));

static string Access(TypeAttributes attributes) => (attributes & TypeAttributes.VisibilityMask) switch
{
    TypeAttributes.Public or TypeAttributes.NestedPublic => "public",
    TypeAttributes.NotPublic or TypeAttributes.NestedAssembly => "internal",
    TypeAttributes.NestedPrivate => "private",
    TypeAttributes.NestedFamily => "protected",
    _ => "protected internal"
};

static string MethodAccess(MethodAttributes attributes) => (attributes & MethodAttributes.MemberAccessMask) switch
{
    MethodAttributes.Public => "public",
    MethodAttributes.Private => "private",
    MethodAttributes.Family => "protected",
    MethodAttributes.Assembly => "internal",
    MethodAttributes.FamORAssem => "protected internal",
    _ => "private protected"
};

static string FieldAccess(FieldAttributes attributes) => (attributes & FieldAttributes.FieldAccessMask) switch
{
    FieldAttributes.Public => "public",
    FieldAttributes.Private => "private",
    FieldAttributes.Family => "protected",
    FieldAttributes.Assembly => "internal",
    FieldAttributes.FamORAssem => "protected internal",
    _ => "private protected"
};

sealed class TypeNames : ISignatureTypeProvider<string, object?>
{
    public string GetTypeFromDefinition(MetadataReader reader, TypeDefinitionHandle handle, byte kind)
    {
        var definition = reader.GetTypeDefinition(handle);
        var name = reader.GetString(definition.Name);
        return definition.IsNested
            ? GetTypeFromDefinition(reader, definition.GetDeclaringType(), kind) + "+" + name
            : Qualify(reader.GetString(definition.Namespace), name);
    }
    public string GetTypeFromReference(MetadataReader reader, TypeReferenceHandle handle, byte kind)
    {
        var reference = reader.GetTypeReference(handle);
        var name = reader.GetString(reference.Name);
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
    public string GetType(MetadataReader reader, EntityHandle handle) => handle.Kind switch
    {
        HandleKind.TypeDefinition => GetTypeFromDefinition(reader, (TypeDefinitionHandle)handle, 0),
        HandleKind.TypeReference => GetTypeFromReference(reader, (TypeReferenceHandle)handle, 0),
        HandleKind.TypeSpecification => reader.GetTypeSpecification((TypeSpecificationHandle)handle).DecodeSignature(this, null),
        _ => handle.Kind.ToString()
    };
    private static string Qualify(string ns, string name) => ns.Length == 0 ? name : ns + "." + name;
}
