using System.Reflection;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using System.Reflection.Emit;
using System.Collections.Immutable;
using System.Text.Json;
using System.Text;

using var file = File.OpenRead(args[0]);
using var pe = new PEReader(file);
var metadata = pe.GetMetadataReader();
var names = new TypeNames();
var types = new List<object>();
var edges = new List<object>();
var assemblyHash = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(File.ReadAllBytes(args[0]))).ToLowerInvariant();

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
            member_kind = "method",
            return_type = signature.ReturnType,
            parameters = signature.ParameterTypes.ToArray(),
            parameter_types = signature.ParameterTypes.ToArray(),
            generic_arity = signature.GenericParameterCount,
            access = MethodAccess(method.Attributes),
            visibility = MethodAccess(method.Attributes),
            static_member = method.Attributes.HasFlag(MethodAttributes.Static),
            metadata_token = MetadataTokens.GetToken(methodHandle),
            signature = $"{signature.ReturnType} {typeName}.{metadata.GetString(method.Name)}" +
                        (signature.GenericParameterCount == 0 ? "" : $"`{signature.GenericParameterCount}") +
                        $"({string.Join(", ", signature.ParameterTypes)})"
        });
    }
    var fields = definition.GetFields().Select(h => {
        var field = metadata.GetFieldDefinition(h);
        return new {
            name = metadata.GetString(field.Name),
            member_kind = "field",
            access = FieldAccess(field.Attributes),
            visibility = FieldAccess(field.Attributes),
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
    if (!definition.BaseType.IsNil)
        edges.Add(Edge("inherits", TypeIdentity(typeName, null, MetadataTokens.GetToken(handle)),
                       TypeIdentity(names.GetType(metadata, definition.BaseType), null, MetadataTokens.GetToken(definition.BaseType)),
                       null, new [] {"static metadata relationship"}));
    foreach (var iface in definition.GetInterfaceImplementations())
    {
        var implementation = metadata.GetInterfaceImplementation(iface);
        edges.Add(Edge("implements", TypeIdentity(typeName, null, MetadataTokens.GetToken(handle)),
                       TypeIdentity(names.GetType(metadata, implementation.Interface), null,
                                    MetadataTokens.GetToken(implementation.Interface)),
                       null, new [] {"static metadata relationship"}));
    }
    foreach (var implementationHandle in definition.GetMethodImplementations())
    {
        var implementation = metadata.GetMethodImplementation(implementationHandle);
        edges.Add(Edge("overrides",
            ResolveTarget(metadata, names, implementation.MethodBody, "calls"),
            ResolveTarget(metadata, names, implementation.MethodDeclaration, "calls"),
            null, new [] {"static metadata relationship"}));
    }
    foreach (var methodHandle in definition.GetMethods())
    {
        var method = metadata.GetMethodDefinition(methodHandle);
        if (method.RelativeVirtualAddress == 0)
            continue;
        var body = pe.GetMethodBody(method.RelativeVirtualAddress);
        var il = body.GetILBytes();
        try
        {
        foreach (var instruction in ReadInstructions(ImmutableArray.Create(il)))
        {
            if (instruction.Operand is not int token)
                continue;
            EntityHandle target;
            try { target = MetadataTokens.EntityHandle(token); }
            catch { continue; }
            string? kind = target.Kind switch
            {
                HandleKind.MethodDefinition or HandleKind.MemberReference or HandleKind.MethodSpecification => "calls",
                HandleKind.FieldDefinition => instruction.OpCode == OpCodes.Stfld || instruction.OpCode == OpCodes.Stsfld
                    ? "writes_field" : "reads_field",
                HandleKind.TypeDefinition or HandleKind.TypeReference or HandleKind.TypeSpecification =>
                    instruction.OpCode == OpCodes.Newobj ? "creates_type" : null,
                _ => null
            };
            if (kind is null)
                continue;
            var destination = ResolveTarget(metadata, names, target, kind);
            edges.Add(Edge(kind,
                TypeIdentity(typeName, metadata.GetString(method.Name), MetadataTokens.GetToken(methodHandle)),
                destination, instruction.Offset, new [] {"static IL metadata; runtime execution not established"}));
            if (kind == "calls" && destination.member == ".ctor")
                edges.Add(Edge("uses_constructor",
                    TypeIdentity(typeName, metadata.GetString(method.Name), MetadataTokens.GetToken(methodHandle)),
                    destination, instruction.Offset, new [] {"static IL metadata; runtime execution not established"}));
        }
        }
        catch (IndexOutOfRangeException)
        {
            edges.Add(Edge("calls", TypeIdentity(typeName, metadata.GetString(method.Name),
                         MetadataTokens.GetToken(methodHandle)),
                         TypeIdentity("<unresolved>", null, null), null,
                         new [] {"malformed or unsupported IL operand"}));
        }
    }
}

Console.WriteLine(JsonSerializer.Serialize(new {
    assembly = Path.GetFullPath(args[0]),
    assembly_sha256 = assemblyHash,
    types,
    edges
}));

object Edge(string kind, (string type, string? member, int? token, string? signature) from,
            (string type, string? member, int? token, string? signature) to, int? offset, string[] unknowns) =>
    new {
        kind,
        from = Identity(from),
        to = Identity(to),
        il_offset = offset?.ToString("X4"),
        source_kind = "metadata_il",
        status = to.type == "<unresolved>" ? "unresolved" : "exact",
        unknowns,
        evidence_id = "ev-" + Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(
            Encoding.UTF8.GetBytes(JsonSerializer.Serialize(new { kind, from, to, offset, assemblyHash })))).ToLowerInvariant()
    };

object Identity((string type, string? member, int? token, string? signature) value) => new {
    assembly_sha256 = assemblyHash, type = value.type, member = value.member,
    signature = value.signature ?? (value.member is null ? value.type : value.type + "." + value.member),
    metadata_token = value.token is null ? null : "0x" + value.token.Value.ToString("X8")
};

(string type, string? member, int? token, string? signature) TypeIdentity(
    string type, string? member, int? token, string? signature = null) =>
    (type, member, token, signature);

(string type, string? member, int? token, string? signature) ResolveTarget(
    MetadataReader reader, TypeNames printer, EntityHandle handle, string kind)
{
    try
    {
        if (handle.Kind == HandleKind.MethodSpecification)
            handle = reader.GetMethodSpecification((MethodSpecificationHandle)handle).Method;
        if (handle.Kind == HandleKind.MethodDefinition)
        {
            var method = reader.GetMethodDefinition((MethodDefinitionHandle)handle);
            var owner = FindOwner(reader, (MethodDefinitionHandle)handle, printer);
            var signature = method.DecodeSignature(printer, null);
            return TypeIdentity(owner, reader.GetString(method.Name), MetadataTokens.GetToken(handle),
                $"{signature.ReturnType} {owner}.{reader.GetString(method.Name)}({string.Join(", ", signature.ParameterTypes)})");
        }
        if (handle.Kind == HandleKind.FieldDefinition)
        {
            var field = reader.GetFieldDefinition((FieldDefinitionHandle)handle);
            var owner = FindFieldOwner(reader, (FieldDefinitionHandle)handle, printer);
            return TypeIdentity(owner, reader.GetString(field.Name), MetadataTokens.GetToken(handle));
        }
        if (handle.Kind == HandleKind.MemberReference)
        {
            var member = reader.GetMemberReference((MemberReferenceHandle)handle);
            var owner = printer.GetType(reader, member.Parent);
            try
            {
                var signature = member.DecodeMethodSignature(printer, null);
                return TypeIdentity(owner, reader.GetString(member.Name), MetadataTokens.GetToken(handle),
                    $"{signature.ReturnType} {owner}.{reader.GetString(member.Name)}({string.Join(", ", signature.ParameterTypes)})");
            }
            catch
            {
                return TypeIdentity(owner, reader.GetString(member.Name), MetadataTokens.GetToken(handle));
            }
        }
        if (handle.Kind is HandleKind.TypeDefinition or HandleKind.TypeReference or HandleKind.TypeSpecification)
            return TypeIdentity(printer.GetType(reader, handle), kind == "creates_type" ? ".ctor" : null,
                                MetadataTokens.GetToken(handle));
    }
    catch { }
    return TypeIdentity("<unresolved>", null, MetadataTokens.GetToken(handle));
}

string FindOwner(MetadataReader reader, MethodDefinitionHandle target, TypeNames printer)
{
    foreach (var handle in reader.TypeDefinitions)
        if (reader.GetTypeDefinition(handle).GetMethods().Contains(target))
            return printer.GetTypeFromDefinition(reader, handle, 0);
    return "<unresolved>";
}

string FindFieldOwner(MetadataReader reader, FieldDefinitionHandle target, TypeNames printer)
{
    foreach (var handle in reader.TypeDefinitions)
        if (reader.GetTypeDefinition(handle).GetFields().Contains(target))
            return printer.GetTypeFromDefinition(reader, handle, 0);
    return "<unresolved>";
}

IEnumerable<(int Offset, OpCode OpCode, object? Operand)> ReadInstructions(ImmutableArray<byte> bytes)
{
    var one = new OpCode[0x100];
    var two = new OpCode[0x100];
    foreach (var field in typeof(OpCodes).GetFields(BindingFlags.Public | BindingFlags.Static))
    {
        if (field.GetValue(null) is not OpCode code) continue;
        var value = unchecked((ushort)code.Value);
        if (value < 0x100) one[value] = code;
        else if ((value & 0xff00) == 0xfe00) two[value & 0xff] = code;
    }
    for (var index = 0; index < bytes.Length;)
    {
        var offset = index;
        var code = bytes[index++];
        if (code == 0xfe && index >= bytes.Length)
            yield break;
        var op = code == 0xfe ? two[bytes[index++]] : one[code];
        if (string.IsNullOrEmpty(op.Name))
            yield break;
        object? operand = null;
        switch (op.OperandType)
        {
            case OperandType.InlineMethod:
            case OperandType.InlineField:
            case OperandType.InlineType:
                if (index + 4 > bytes.Length) yield break;
                operand = BitConverter.ToInt32(bytes.Slice(index, 4).ToArray()); index += 4; break;
            default:
                var size = op.OperandType switch {
                    OperandType.ShortInlineI or OperandType.ShortInlineVar => 1,
                    OperandType.InlineI or OperandType.InlineBrTarget => 4,
                    OperandType.InlineVar => 2,
                    OperandType.InlineI8 or OperandType.InlineR => 8,
                    OperandType.ShortInlineR => 4,
                    OperandType.InlineSwitch when index + 4 <= bytes.Length =>
                        4 + 4 * BitConverter.ToInt32(bytes.Slice(index, 4).ToArray()),
                    _ => 0
                };
                if (index + size > bytes.Length) yield break;
                index += size; break;
        }
        yield return (offset, op, operand);
    }
}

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
