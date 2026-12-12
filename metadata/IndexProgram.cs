using System.Reflection;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using System.Reflection.Emit;
using System.Collections.Immutable;
using System.Text.Json;
using System.Text;

// Usage: Index ASSEMBLY [--types-only]. --types-only skips IL edges (rwfind's type index).
var typesOnly = args.Contains("--types-only");
using var file = File.OpenRead(args[0]);
var assemblyHash = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(file)).ToLowerInvariant();
file.Position = 0;
using var pe = new PEReader(file);
var metadata = pe.GetMetadataReader();
var names = new TypeNames();
var assemblyName = metadata.IsAssembly ? metadata.GetString(metadata.GetAssemblyDefinition().Name) : null;
var types = new List<object>();
var edges = new List<object>();

var one = new OpCode[0x100];
var two = new OpCode[0x100];
foreach (var field in typeof(OpCodes).GetFields(BindingFlags.Public | BindingFlags.Static))
{
    if (field.GetValue(null) is not OpCode code) continue;
    var value = unchecked((ushort)code.Value);
    if (value < 0x100) one[value] = code;
    else if ((value & 0xff00) == 0xfe00) two[value & 0xff] = code;
}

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
        var parameterNames = new string[signature.ParameterTypes.Length];
        foreach (var parameterHandle in method.GetParameters())
        {
            var parameter = metadata.GetParameter(parameterHandle);
            if (parameter.SequenceNumber > 0 && parameter.SequenceNumber <= parameterNames.Length)
                parameterNames[parameter.SequenceNumber - 1] = metadata.GetString(parameter.Name);
        }
        var attributes = method.Attributes;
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
            parameter_names = parameterNames,
            is_virtual = attributes.HasFlag(MethodAttributes.Virtual),
            is_abstract = attributes.HasFlag(MethodAttributes.Abstract),
            is_override = attributes.HasFlag(MethodAttributes.Virtual) && !attributes.HasFlag(MethodAttributes.NewSlot),
            is_final = attributes.HasFlag(MethodAttributes.Final),
            special_name = attributes.HasFlag(MethodAttributes.SpecialName),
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
            field_type = field.DecodeSignature(names, null),
            access = FieldAccess(field.Attributes),
            visibility = FieldAccess(field.Attributes),
            static_member = field.Attributes.HasFlag(FieldAttributes.Static),
            is_const = field.Attributes.HasFlag(FieldAttributes.Literal),
            is_readonly = field.Attributes.HasFlag(FieldAttributes.InitOnly),
            metadata_token = MetadataTokens.GetToken(h)
        };
    }).ToArray();
    var events = definition.GetEvents().Select(h => {
        var @event = metadata.GetEventDefinition(h);
        return new {
            name = metadata.GetString(@event.Name),
            event_type = names.GetType(metadata, @event.Type),
            access = @event.GetAccessors().Adder.IsNil
                ? "unknown"
                : MethodAccess(metadata.GetMethodDefinition(@event.GetAccessors().Adder).Attributes),
            metadata_token = MetadataTokens.GetToken(h)
        };
    }).ToArray();
    var properties = definition.GetProperties().Select(h => {
        var property = metadata.GetPropertyDefinition(h);
        var accessors = property.GetAccessors();
        var getter = accessors.Getter.IsNil ? (MethodAttributes?)null : metadata.GetMethodDefinition(accessors.Getter).Attributes;
        var setter = accessors.Setter.IsNil ? (MethodAttributes?)null : metadata.GetMethodDefinition(accessors.Setter).Attributes;
        var signature = property.DecodeSignature(names, null);
        return new {
            name = metadata.GetString(property.Name),
            member_kind = "property",
            property_type = signature.ReturnType,
            parameter_types = signature.ParameterTypes.ToArray(),
            getter = getter is null ? null : MethodAccess(getter.Value),
            setter = setter is null ? null : MethodAccess(setter.Value),
            static_member = ((getter ?? setter) ?? default(MethodAttributes)).HasFlag(MethodAttributes.Static),
            is_virtual = ((getter ?? setter) ?? default(MethodAttributes)).HasFlag(MethodAttributes.Virtual),
            is_abstract = ((getter ?? setter) ?? default(MethodAttributes)).HasFlag(MethodAttributes.Abstract),
            metadata_token = MetadataTokens.GetToken(h)
        };
    }).ToArray();
    var baseName = definition.BaseType.IsNil ? null : names.GetType(metadata, definition.BaseType);
    var isInterface = (definition.Attributes & TypeAttributes.ClassSemanticsMask) == TypeAttributes.Interface;
    types.Add(new {
        name = typeName,
        @namespace = metadata.GetString(definition.Namespace),
        short_name = metadata.GetString(definition.Name),
        declaring_type = definition.IsNested ? names.GetTypeFromDefinition(metadata, definition.GetDeclaringType(), 0) : null,
        kind = isInterface ? "interface"
             : baseName == "System.Enum" ? "enum"
             : baseName == "System.ValueType" && typeName != "System.Enum" ? "struct"
             : baseName == "System.MulticastDelegate" ? "delegate"
             : "class",
        access = Access(definition.Attributes),
        is_abstract = !isInterface && definition.Attributes.HasFlag(TypeAttributes.Abstract),
        is_sealed = definition.Attributes.HasFlag(TypeAttributes.Sealed),
        is_static = definition.Attributes.HasFlag(TypeAttributes.Abstract) && definition.Attributes.HasFlag(TypeAttributes.Sealed),
        generic_parameters = definition.GetGenericParameters()
            .Select(g => metadata.GetString(metadata.GetGenericParameter(g).Name)).ToArray(),
        interfaces = definition.GetInterfaceImplementations()
            .Select(i => names.GetType(metadata, metadata.GetInterfaceImplementation(i).Interface)).ToArray(),
        interface_assemblies = definition.GetInterfaceImplementations()
            .Select(i => AssemblyScope(metadata.GetInterfaceImplementation(i).Interface)).ToArray(),
        base_type = baseName,
        base_assembly = AssemblyScope(definition.BaseType),
        metadata_token = MetadataTokens.GetToken(handle),
        methods,
        fields,
        properties,
        events
    });
    if (typesOnly)
        continue;
    if (!definition.BaseType.IsNil)
        edges.Add(Edge("inherits", TypeIdentity(typeName, null, MetadataTokens.GetToken(handle), scope: assemblyName),
                       TypeIdentity(names.GetType(metadata, definition.BaseType), null, MetadataTokens.GetToken(definition.BaseType),
                                    scope: AssemblyScope(definition.BaseType)),
                       null, new [] {"static metadata relationship"}));
    foreach (var iface in definition.GetInterfaceImplementations())
    {
        var implementation = metadata.GetInterfaceImplementation(iface);
        edges.Add(Edge("implements", TypeIdentity(typeName, null, MetadataTokens.GetToken(handle), scope: assemblyName),
                       TypeIdentity(names.GetType(metadata, implementation.Interface), null,
                                    MetadataTokens.GetToken(implementation.Interface), scope: AssemblyScope(implementation.Interface)),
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
        var source = ResolveTarget(metadata, names, methodHandle, "calls");
        var body = pe.GetMethodBody(method.RelativeVirtualAddress);
        var il = body.GetILContent();
        try
        {
        foreach (var instruction in ReadInstructions(il))
        {
            if (instruction.Operand is not int token)
                continue;
            EntityHandle target;
            try { target = MetadataTokens.EntityHandle(token); }
            catch { continue; }
            // ldftn takes an address, and a MemberReference can also refer
            // to a field. Only actual call instructions establish call sites.
            var op = instruction.OpCode;
            string? kind = op.OperandType switch
            {
                OperandType.InlineMethod when op == OpCodes.Call || op == OpCodes.Callvirt
                    || op == OpCodes.Newobj || op == OpCodes.Jmp => "calls",
                OperandType.InlineField => op == OpCodes.Stfld || op == OpCodes.Stsfld
                    ? "writes_field" : "reads_field",
                _ => null
            };
            if (kind is null)
                continue;
            var destination = ResolveTarget(metadata, names, target, kind);
            edges.Add(Edge(kind, source, destination, instruction.Offset,
                new [] {"static IL metadata; runtime execution not established"}, op.Name));
            if (kind == "calls" && destination.member == ".ctor")
                edges.Add(Edge("uses_constructor", source, destination, instruction.Offset,
                    new [] {"static IL metadata; runtime execution not established"}, op.Name));
        }
        }
        catch (IndexOutOfRangeException)
        {
            edges.Add(Edge("calls", source,
                         TypeIdentity("<unresolved>", null, null), null,
                         new [] {"malformed or unsupported IL operand"}));
        }
    }
}

Console.WriteLine(JsonSerializer.Serialize(new {
    assembly = Path.GetFullPath(args[0]),
    assembly_name = assemblyName,
    assembly_sha256 = assemblyHash,
    types,
    edges
}));

object Edge(string kind, (string type, string? member, int? token, string? signature, string? assembly) from,
            (string type, string? member, int? token, string? signature, string? assembly) to,
            int? offset, string[] unknowns, string? opcode = null) =>
    new {
        kind,
        from = Identity(from),
        to = Identity(to),
        il_offset = offset?.ToString("X4"),
        opcode,
        source_kind = "metadata_il",
        status = to.type == "<unresolved>" || kind is "calls" or "uses_constructor" && to.signature is null
            ? "unresolved" : "exact",
        unknowns,
        evidence_id = "ev-" + Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(
            Encoding.UTF8.GetBytes(JsonSerializer.Serialize(new { kind, from = Identity(from), to = Identity(to), offset, assemblyHash })))).ToLowerInvariant()
    };

object Identity((string type, string? member, int? token, string? signature, string? assembly) value) => new {
    assembly_sha256 = value.assembly == assemblyName && (value.token >> 24) is 0x02 or 0x04 or 0x06
        ? assemblyHash : null,
    assembly_name = value.assembly, type = value.type, member = value.member,
    signature = value.signature ?? (value.member is null ? value.type : value.type + "." + value.member),
    metadata_token = value.token is null ? null : "0x" + value.token.Value.ToString("X8")
};

(string type, string? member, int? token, string? signature, string? assembly) TypeIdentity(
    string type, string? member, int? token, string? signature = null, string? scope = null) =>
    (type, member, token, signature, scope);

string? AssemblyScope(EntityHandle handle)
{
    while (!handle.IsNil)
    {
        switch (handle.Kind)
        {
            case HandleKind.TypeReference:
                handle = metadata.GetTypeReference((TypeReferenceHandle)handle).ResolutionScope;
                break;
            case HandleKind.AssemblyReference:
                return metadata.GetString(metadata.GetAssemblyReference((AssemblyReferenceHandle)handle).Name);
            case HandleKind.TypeDefinition:
            case HandleKind.ModuleDefinition:
                return assemblyName;
            default:
                return null;
        }
    }
    return null;
}

(string type, string? member, int? token, string? signature, string? assembly) ResolveTarget(
    MetadataReader reader, TypeNames printer, EntityHandle handle, string kind)
{
    try
    {
        if (handle.Kind == HandleKind.MethodSpecification)
            handle = reader.GetMethodSpecification((MethodSpecificationHandle)handle).Method;
        if (handle.Kind == HandleKind.MethodDefinition)
        {
            var method = reader.GetMethodDefinition((MethodDefinitionHandle)handle);
            var owner = printer.GetTypeFromDefinition(reader, method.GetDeclaringType(), 0);
            var signature = method.DecodeSignature(printer, null);
            return TypeIdentity(owner, reader.GetString(method.Name), MetadataTokens.GetToken(handle),
                MethodSignature(signature, owner, reader.GetString(method.Name)), assemblyName);
        }
        if (handle.Kind == HandleKind.FieldDefinition)
        {
            var field = reader.GetFieldDefinition((FieldDefinitionHandle)handle);
            var owner = printer.GetTypeFromDefinition(reader, field.GetDeclaringType(), 0);
            return TypeIdentity(owner, reader.GetString(field.Name), MetadataTokens.GetToken(handle), scope: assemblyName);
        }
        if (handle.Kind == HandleKind.MemberReference)
        {
            var member = reader.GetMemberReference((MemberReferenceHandle)handle);
            var owner = printer.GetType(reader, member.Parent);
            try
            {
                var signature = member.DecodeMethodSignature(printer, null);
                return TypeIdentity(owner, reader.GetString(member.Name), MetadataTokens.GetToken(handle),
                    MethodSignature(signature, owner, reader.GetString(member.Name)), AssemblyScope(member.Parent));
            }
            catch
            {
                return TypeIdentity(owner, reader.GetString(member.Name), MetadataTokens.GetToken(handle),
                    scope: AssemblyScope(member.Parent));
            }
        }
        if (handle.Kind is HandleKind.TypeDefinition or HandleKind.TypeReference or HandleKind.TypeSpecification)
            return TypeIdentity(printer.GetType(reader, handle), kind == "creates_type" ? ".ctor" : null,
                                MetadataTokens.GetToken(handle));
    }
    catch { }
    return TypeIdentity("<unresolved>", null, MetadataTokens.GetToken(handle));
}

static string MethodSignature(MethodSignature<string> signature, string type, string member) =>
    $"{signature.ReturnType} {type}.{member}" +
    (signature.GenericParameterCount == 0 ? "" : "`" + signature.GenericParameterCount) +
    $"({string.Join(", ", signature.ParameterTypes)})";

IEnumerable<(int Offset, OpCode OpCode, object? Operand)> ReadInstructions(ImmutableArray<byte> bytes)
{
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
                    OperandType.ShortInlineI or OperandType.ShortInlineVar or OperandType.ShortInlineBrTarget => 1,
                    OperandType.InlineI or OperandType.InlineBrTarget or OperandType.InlineString
                        or OperandType.InlineTok or OperandType.InlineSig => 4,
                    OperandType.InlineVar => 2,
                    OperandType.InlineI8 or OperandType.InlineR => 8,
                    OperandType.ShortInlineR => 4,
                    OperandType.InlineSwitch when index + 4 <= bytes.Length =>
                        4 + 4 * BitConverter.ToInt32(bytes.Slice(index, 4).ToArray()),
                    _ => 0
                };
                if (size < 0 || size > bytes.Length - index) yield break;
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
    TypeAttributes.NestedFamANDAssem => "private protected",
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
