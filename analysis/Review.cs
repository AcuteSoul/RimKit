using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using System.Globalization;
using System.Text.RegularExpressions;

static partial class Program
{
    // Restrict rules to the immediate callback body. Helpers and deferred delegates
    // are not evidence of work performed on every tick.
    static bool Direct(SyntaxNode node) => node is not (AnonymousFunctionExpressionSyntax or LocalFunctionStatementSyntax);

    static ExpressionSyntax? SimpleReturn(MethodDeclarationSyntax method) =>
        method.ExpressionBody?.Expression ?? (method.Body?.Statements is [ReturnStatementSyntax r] ? r.Expression : null);

    static bool Unconditional(InvocationExpressionSyntax call, MethodDeclarationSyntax method) =>
        method.ExpressionBody?.Expression == call ||
        (call.Parent is ExpressionStatementSyntax statement && statement.Parent == method.Body &&
         !method.Body!.Statements.TakeWhile(s => s != statement).Any(s => s is not LocalDeclarationStatementSyntax));

    static ExpressionSyntax? Toil(YieldStatementSyntax step)
    {
        if (step.Expression is InvocationExpressionSyntax { Expression: MemberAccessExpressionSyntax method }
            && method.Name.Identifier.ValueText == "WithProgressBarToilDelay")
            return method.Expression;
        return step.Expression;
    }

    static object Review(CSharpCompilation compilation)
    {
        var results = new List<object>();
        var components = new List<object>();
        var tickers = new List<object>();
        void Risk(string code, SyntaxNode node, string message, SyntaxNode? related = null) =>
            results.Add(new { code, site = At(node), message, related = related == null ? null : At(related) });

        foreach (var tree in compilation.SyntaxTrees)
        {
            var model = compilation.GetSemanticModel(tree);
            foreach (var cls in tree.GetRoot().DescendantNodes().OfType<ClassDeclarationSyntax>())
            {
                if (cls.BaseList == null || model.GetDeclaredSymbol(cls) is not INamedTypeSymbol symbol) continue;
                string type = symbol.ToDisplayString();
                string parent = cls.BaseList.Types.First().Type.GetLastToken().ValueText;
                var methods = cls.Members.OfType<MethodDeclarationSyntax>().ToArray();
                if (parent == "CompProperties")
                {
                    foreach (var assignment in cls.Members.OfType<ConstructorDeclarationSyntax>()
                                 .SelectMany(c => c.DescendantNodes(Direct).OfType<AssignmentExpressionSyntax>()))
                    {
                        if (assignment.Left.GetLastToken().ValueText != "compClass" ||
                            assignment.Right is not TypeOfExpressionSyntax t) continue;
                        var bound = model.GetTypeInfo(t.Type).Type;
                        if (bound != null && bound.TypeKind != TypeKind.Error)
                            components.Add(new { type, target = bound.ToDisplayString(), site = At(assignment) });
                    }
                }
                if (parent == "StatPart") CheckMultiplier(methods, Risk);
                foreach (var method in methods)
                {
                    string name = method.Identifier.ValueText;
                    var calls = method.DescendantNodes(Direct).OfType<InvocationExpressionSyntax>().ToArray();
                    if (parent == "ThingComp" && name is "CompTick" or "CompTickRare" or "CompTickLong")
                        tickers.Add(new { type, name, site = At(method) });

                    if (name is "ExposeData" or "PostExposeData" or "CompExposeData")
                    {
                        if (calls.Any(c => CallName(c) is "EnterNode" or "ExitNode")) continue;
                        var seen = new Dictionary<string, InvocationExpressionSyntax>();
                        foreach (var call in calls.Where(IsScribe))
                        {
                            if (call.Parent?.Parent != method.Body || Key(call, model) is not string key) continue;
                            if (!seen.TryAdd(key, call))
                                Risk("reused_save_key", call, $"Two direct Scribe calls share '{key}' in {name}. Check for overwritten state.", seen[key]);
                        }
                    }

                    if (parent == "JobDriver" && name == "MakeNewToils" && method.Body != null)
                    {
                        var steps = method.Body.Statements.OfType<YieldStatementSyntax>()
                            .Select(Toil).OfType<InvocationExpressionSyntax>().ToArray();
                        if (steps.Length == 2 && method.Body.Statements.OfType<YieldStatementSyntax>().Count() == 2 && steps[0].Expression.ToString() == "Toils_Goto.GotoThing" &&
                            steps[1].Expression.ToString() == "Toils_General.Wait" &&
                            method.Body.Statements.All(s => s is YieldStatementSyntax ||
                                (s is ExpressionStatementSyntax { Expression: InvocationExpressionSyntax guard } &&
                                 CallName(guard).StartsWith("FailOn", StringComparison.Ordinal))))
                            Risk("travel_wait_only", steps[1], "Driver only moves and waits. Verify what clears demand after success to prevent immediate reissue.", steps[0]);
                    }
                    if (parent is "WorkGiver_Scanner" or "WorkGiver" && name == "HasJobOnThing" &&
                        SimpleReturn(method) is InvocationExpressionSyntax test &&
                        CallName(test) is "CanReserve" or "CanReserveAndReach")
                        Risk("reservation_only", test, "Eligibility only checks reservation or reachability here. Compare target filtering and driver cancellation conditions.");

                    if (name is not ("Tick" or "CompTick" or "CompPostTick" or "GameComponentTick" or "MapComponentTick")) continue;
                    foreach (var call in calls)
                    {
                        if (CallName(call) == "AddHediff" && Unconditional(call, method))
                            Risk("tick_add_hediff", call, $"Direct AddHediff in {name}. Check repeat application, stacking and removal.");
                        if (CallName(call) is "ToList" or "ToArray" &&
                            call.DescendantNodes().OfType<IdentifierNameSyntax>().Any(id =>
                                id.Identifier.ValueText is "AllThings" or "AllPawnsSpawned" or "AllMaps"))
                            Risk("tick_collection_copy", call, $"{name} materializes a map collection. Check gating and allocation frequency.");
                    }
                }
            }
        }
        return new { results, components, tickers };
    }

    // Only compare one literal multiplier to one matching-format explanation.
    static void CheckMultiplier(MethodDeclarationSyntax[] methods, Action<string, SyntaxNode, string, SyntaxNode?> risk)
    {
        var factors = methods.Where(m => m.Identifier.ValueText == "TransformValue")
            .SelectMany(m => m.DescendantNodes(Direct).OfType<AssignmentExpressionSyntax>()
                .Where(a => a.IsKind(SyntaxKind.MultiplyAssignmentExpression) &&
                    m.ParameterList.Parameters.Any(p => p.Modifiers.Any(SyntaxKind.RefKeyword) &&
                        p.Identifier.ValueText == a.Left.ToString()))).ToArray();
        if (factors.Length != 1 || factors[0].Right is not LiteralExpressionSyntax literal ||
            !literal.IsKind(SyntaxKind.NumericLiteralExpression)) return;
        var labels = methods.Where(m => m.Identifier.ValueText == "ExplanationPart")
            .SelectMany(m => m.DescendantNodes(Direct).OfType<LiteralExpressionSyntax>())
            .Where(s => s.IsKind(SyntaxKind.StringLiteralExpression)).ToArray();
        if (labels.Length != 1) return;
        var match = Regex.Match(labels[0].Token.ValueText, @"(?:^|\s)[x×]\s*([0-9]+(?:\.[0-9]+)?)\s*$");
        if (match.Success && double.TryParse(match.Groups[1].Value, CultureInfo.InvariantCulture, out double shown) &&
            Math.Abs(shown - Convert.ToDouble(literal.Token.Value)) > 1e-5)
            risk("stat_multiplier_label", labels[0], "Displayed multiplier differs from the literal applied to the stat.", factors[0]);
    }
}
