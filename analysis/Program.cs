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

    static string CallName(InvocationExpressionSyntax call) =>
        call.Expression is MemberAccessExpressionSyntax access ? access.Name.Identifier.ValueText :
        call.Expression is SimpleNameSyntax name ? name.Identifier.ValueText : "";

    static bool IsScribe(InvocationExpressionSyntax call) =>
        call.Expression is MemberAccessExpressionSyntax access && CallName(call) == "Look" &&
        access.Expression.GetLastToken().ValueText.StartsWith("Scribe_", StringComparison.Ordinal);

    static ArgumentSyntax? KeyArgument(InvocationExpressionSyntax call)
    {
        var args = call.ArgumentList.Arguments;
        return args.FirstOrDefault(a => a.NameColon?.Name.Identifier.ValueText is "label" or "key")
            ?? (args.Count >= 2 && args[1].NameColon == null ? args[1] : null);
    }

    static string? Key(InvocationExpressionSyntax call, SemanticModel model)
    {
        var argument = KeyArgument(call);
        return argument != null && model.GetConstantValue(argument.Expression) is { HasValue: true, Value: string key }
            ? key : null;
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
