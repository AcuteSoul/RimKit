// Parse a source snapshot. No mod project, assembly, analyzer or generator is loaded.
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using System.Text.Json;

record Query(Dictionary<string, string> Files, string? Field, string? Owner);
record Site(string file, int line, int column);

static partial class Program
{
    static Site At(SyntaxNode node)
    {
        var pos = node.GetLocation().GetLineSpan().StartLinePosition;
        return new(node.SyntaxTree.FilePath, pos.Line + 1, pos.Character + 1);
    }

    static string Short(SyntaxNode expression)
    {
        var s = expression.ToString().Replace('\n', ' ').Replace('\r', ' ').Trim();
        return s.Length <= 120 ? s : s.Substring(0, 117) + "...";
    }

    static string? Guard(SyntaxNode node)
    {
        foreach (var parent in node.Ancestors())
        {
            if (parent is AnonymousFunctionExpressionSyntax or LocalFunctionStatementSyntax) break;
            if (parent is IfStatementSyntax test && !test.Condition.Span.Contains(node.Span))
                return (test.Else?.Span.Contains(node.Span) == true ? "else of " : "") + Short(test.Condition);
        }
        return null;
    }

    static string CallName(InvocationExpressionSyntax call) =>
        call.Expression is MemberAccessExpressionSyntax access ? access.Name.Identifier.ValueText :
        call.Expression is SimpleNameSyntax name ? name.Identifier.ValueText : "";

    static bool IsScribe(InvocationExpressionSyntax call) =>
        call.Expression is MemberAccessExpressionSyntax access && CallName(call) == "Look" &&
        access.Expression.GetLastToken().ValueText.StartsWith("Scribe_", StringComparison.Ordinal);

    static string? Key(InvocationExpressionSyntax call, SemanticModel model) =>
        call.ArgumentList.Arguments.Count >= 2 &&
        model.GetConstantValue(call.ArgumentList.Arguments[1].Expression) is { HasValue: true, Value: string key }
            ? key : null;

    static (string kind, string? value) Access(IdentifierNameSyntax name, SemanticModel model)
    {
        ExpressionSyntax expr = name;
        if (name.Parent is MemberAccessExpressionSyntax m && m.Name == name) expr = m;
        while (expr.Parent is ParenthesizedExpressionSyntax p) expr = p;
        if (expr.Parent is AssignmentExpressionSyntax assign && assign.Left == expr)
            return (assign.IsKind(SyntaxKind.SimpleAssignmentExpression) ? "write" : "read_write", Short(assign.Right));
        if (expr.Parent?.Kind() is SyntaxKind.PreIncrementExpression or SyntaxKind.PostIncrementExpression
            or SyntaxKind.PreDecrementExpression or SyntaxKind.PostDecrementExpression)
            return ("read_write", Short(expr.Parent));
        if (expr.Parent is RefExpressionSyntax) return ("ref", null);
        SyntaxNode part = expr;
        while (part.Parent is ArgumentSyntax { Parent: TupleExpressionSyntax tuple }) part = tuple;
        if (part != expr && part.Parent is AssignmentExpressionSyntax pair && pair.Left == part)
            return ("write", "deconstruction");
        if (expr.Parent is ArgumentSyntax arg)
        {
            if (arg.RefKindKeyword.IsKind(SyntaxKind.OutKeyword)) return ("out", null);
            if (arg.RefKindKeyword.IsKind(SyntaxKind.RefKeyword))
            {
                if (arg.Parent?.Parent is InvocationExpressionSyntax call && IsScribe(call))
                    return ("scribe", Key(call, model));
                return ("ref", null);
            }
        }
        return ("read", null);
    }

    static object State(CSharpCompilation compilation, Query query)
    {
        var symbols = compilation.GetSymbolsWithName(query.Field!, SymbolFilter.Member)
            .Where(s => s is IFieldSymbol or IPropertySymbol && !s.IsImplicitlyDeclared &&
                (query.Owner == null || s.ContainingType.ToDisplayString() == query.Owner)).ToArray();
        var owners = symbols.Select(s => s.ContainingType.ToDisplayString()).OrderBy(s => s).ToArray();
        var results = new List<object>();
        int unresolved = 0;
        if (symbols.Length == 1)
        {
            var target = symbols.Single();
            foreach (var declaration in target.DeclaringSyntaxReferences)
            {
                var node = declaration.GetSyntax();
                var init = node switch {
                    VariableDeclaratorSyntax v => v.Initializer?.Value,
                    PropertyDeclarationSyntax p => p.Initializer?.Value, _ => null };
                results.Add(new { site = At(node), kind = "declaration", value = init == null ? null : Short(init) });
            }
            foreach (var tree in compilation.SyntaxTrees)
            {
                var model = compilation.GetSemanticModel(tree);
                foreach (var name in tree.GetRoot().DescendantNodes().OfType<IdentifierNameSyntax>())
                {
                    if (name.Identifier.ValueText != query.Field || name.Ancestors().OfType<InvocationExpressionSyntax>()
                        .Any(c => c.Expression is IdentifierNameSyntax id && id.Identifier.ValueText == "nameof")) continue;
                    var bound = model.GetSymbolInfo(name).Symbol;
                    if (bound == null) { unresolved++; continue; }
                    var (kind, value) = Access(name, model);
                    var member = model.GetEnclosingSymbol(name.SpanStart)?.ToDisplayString();
                    if (!SymbolEqualityComparer.Default.Equals(bound.OriginalDefinition, target.OriginalDefinition))
                    {
                        // Only report an excluded assignment in the declaring type, never a hit on the field.
                        if (bound is IParameterSymbol or ILocalSymbol && kind is "write" or "read_write"
                            && SymbolEqualityComparer.Default.Equals(bound.ContainingType, target.ContainingType))
                            results.Add(new { site = At(name), kind = "excluded", member,
                                message = $"{member} writes a same-name {bound.Kind.ToString().ToLowerInvariant()}. {target} is unchanged by this assignment." });
                        continue;
                    }
                    results.Add(new { site = At(name), kind, value, member, guard = Guard(name) });
                }
            }
        }
        return new { owners, results, unresolved };
    }

    static void Main()
    {
        var query = JsonSerializer.Deserialize<Query>(Console.OpenStandardInput())!;
        var trees = query.Files.Select(pair => CSharpSyntaxTree.ParseText(pair.Value, path: pair.Key)).ToArray();
        var errors = trees.SelectMany(t => t.GetDiagnostics()).Where(d => d.Severity == DiagnosticSeverity.Error)
            .Take(5).Select(d => d.ToString()).ToArray();
        var compilation = CSharpCompilation.Create("SourceSnapshot", trees,
            new[] { MetadataReference.CreateFromFile(typeof(object).Assembly.Location) },
            new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary));
        object report = query.Field == null ? Review(compilation) : State(compilation, query);
        JsonSerializer.Serialize(Console.OpenStandardOutput(), new { report, errors });
    }
}
