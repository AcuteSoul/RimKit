using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

static partial class Program
{
    record GuardMatch(ExpressionSyntax Condition, string Kind, Site Site)
    {
        public string Text => Kind switch
        {
            "else" => "else of " + Short(Condition),
            "conditional_false" => "false branch of " + Short(Condition),
            "after_early_return" => "after return if " + Short(Condition),
            _ => Short(Condition)
        };
    }

    static GuardMatch? Guard(SyntaxNode node)
    {
        for (var child = node; child.Parent is SyntaxNode parent; child = parent)
        {
            if (parent is AnonymousFunctionExpressionSyntax or LocalFunctionStatementSyntax or BaseMethodDeclarationSyntax
                or AccessorDeclarationSyntax) break;
            if (parent is IfStatementSyntax test && child != test.Condition)
                return new(test.Condition, child == test.Else ? "else" : "if", At(test.Condition));
            if (parent is ConditionalExpressionSyntax choice && child != choice.Condition)
                return new(choice.Condition, child == choice.WhenTrue ? "conditional_true" : "conditional_false", At(choice.Condition));
            if (parent is BlockSyntax block && child is StatementSyntax statement)
            {
                var previous = block.Statements.TakeWhile(s => s != statement).LastOrDefault();
                if (previous is IfStatementSyntax { Else: null } early &&
                    early.Statement is ReturnStatementSyntax or BlockSyntax { Statements: [ReturnStatementSyntax] })
                    return new(early.Condition, "after_early_return", At(early.Condition));
            }
        }
        return null;
    }

    static (string kind, string? value, string? transition, InvocationExpressionSyntax? scribe,
        ExpressionSyntax? assigned) Access(IdentifierNameSyntax name, SemanticModel model)
    {
        ExpressionSyntax expr = name;
        if (name.Parent is MemberAccessExpressionSyntax m && m.Name == name) expr = m;
        while (expr.Parent is ParenthesizedExpressionSyntax p) expr = p;
        if (expr.Parent is AssignmentExpressionSyntax assign && assign.Left == expr)
        {
            bool simple = assign.IsKind(SyntaxKind.SimpleAssignmentExpression);
            return (simple ? "write" : "read_write", Short(assign.Right), Short(assign), null, simple ? assign.Right : null);
        }
        if (expr.Parent?.Kind() is SyntaxKind.PreIncrementExpression or SyntaxKind.PostIncrementExpression
            or SyntaxKind.PreDecrementExpression or SyntaxKind.PostDecrementExpression)
            return ("read_write", Short(expr.Parent), Short(expr.Parent), null, null);
        if (expr.Parent is RefExpressionSyntax) return ("ref", null, Short(expr.Parent), null, null);
        SyntaxNode part = expr;
        while (part.Parent is ArgumentSyntax { Parent: TupleExpressionSyntax tuple }) part = tuple;
        if (part != expr && part.Parent is AssignmentExpressionSyntax pair && pair.Left == part)
            return ("write", "deconstruction", Short(pair), null, null);
        if (expr.Parent is ArgumentSyntax arg)
        {
            if (arg.RefKindKeyword.IsKind(SyntaxKind.OutKeyword)) return ("out", null, Short(arg), null, null);
            if (arg.RefKindKeyword.IsKind(SyntaxKind.RefKeyword))
            {
                if (arg.Parent?.Parent is InvocationExpressionSyntax call && IsScribe(call))
                    return ("scribe", Key(call, model), Short(call), call, null);
                return ("ref", null, Short(arg), null, null);
            }
        }
        return ("read", null, null, null, null);
    }

    static bool SameSymbol(ISymbol? left, ISymbol? right) =>
        left != null && right != null && SymbolEqualityComparer.Default.Equals(left.OriginalDefinition, right.OriginalDefinition);

    static ExpressionSyntax Unwrap(ExpressionSyntax expr)
    {
        while (expr is ParenthesizedExpressionSyntax parenthesized) expr = parenthesized.Expression;
        return expr;
    }

    static bool OwnMember(ExpressionSyntax expr, ISymbol member) =>
        member.IsStatic || Unwrap(expr) is IdentifierNameSyntax or MemberAccessExpressionSyntax
            { Expression: ThisExpressionSyntax };

    static IEnumerable<object> BackingLinks(SemanticModel model, SyntaxNode root, ISymbol target)
    {
        foreach (var syntax in root.DescendantNodes().OfType<PropertyDeclarationSyntax>())
        {
            if (model.GetDeclaredSymbol(syntax) is not IPropertySymbol property ||
                !(target is IFieldSymbol && SameSymbol(target.ContainingType, property.ContainingType)
                  || SameSymbol(target, property))) continue;
            var accessors = syntax.AccessorList?.Accessors ?? default;
            var getter = accessors.FirstOrDefault(a => a.IsKind(SyntaxKind.GetAccessorDeclaration));
            var read = syntax.ExpressionBody?.Expression ?? getter?.ExpressionBody?.Expression ??
                (getter?.Body?.Statements is [ReturnStatementSyntax r] ? r.Expression : null);
            if (read != null && Link(read, "read", read) is object reader) yield return reader;

            var setter = accessors.FirstOrDefault(a => a.IsKind(SyntaxKind.SetAccessorDeclaration) ||
                a.IsKind(SyntaxKind.InitAccessorDeclaration));
            var write = setter?.ExpressionBody?.Expression ??
                (setter?.Body?.Statements is [ExpressionStatementSyntax s] ? s.Expression : null);
            if (write is AssignmentExpressionSyntax assign && assign.IsKind(SyntaxKind.SimpleAssignmentExpression) &&
                Unwrap(assign.Right) is IdentifierNameSyntax value && value.Identifier.ValueText == "value" &&
                model.GetSymbolInfo(value).Symbol is IParameterSymbol &&
                Link(assign.Left, "write", assign) is object writer) yield return writer;

            object? Link(ExpressionSyntax expr, string access, SyntaxNode site)
            {
                if (model.GetSymbolInfo(Unwrap(expr)).Symbol is not IFieldSymbol field ||
                    !SameSymbol(field.ContainingType, property.ContainingType) || !OwnMember(expr, field) ||
                    (!SameSymbol(target, field) && !SameSymbol(target, property))) return null;
                var declaration = field.OriginalDefinition.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax();
                return new { site = At(site), kind = "property_backing", access, member = property.ToDisplayString(),
                    backing_field = field.ToDisplayString(), storage = field.IsStatic ? "static" : "instance",
                    related = declaration == null ? null : At(declaration) };
            }
        }
    }

    static IMethodSymbol MethodDefinition(IMethodSymbol method)
    {
        var definition = (method.ReducedFrom ?? method).OriginalDefinition;
        return definition.PartialDefinitionPart ?? definition;
    }

    static string? Lifecycle(IMethodSymbol? method) => method?.MethodKind switch
    {
        MethodKind.Constructor or MethodKind.StaticConstructor => "constructor",
        MethodKind.Ordinary when method.Name is "ExposeData" or "PostExposeData" or "CompExposeData" or
            "PostLoadInit" or "FinalizeInit" or "StartedNewGame" or "LoadedGame" or "MapGenerated" or "MapRemoved" or
            "PostSpawnSetup" or "PostDeSpawn" or "PostDestroy" => method.Name,
        _ => null
    };

    static string? LoadPhase(GuardMatch? guard)
    {
        if (guard?.Kind != "if" || Unwrap(guard.Condition) is not BinaryExpressionSyntax equal ||
            !equal.IsKind(SyntaxKind.EqualsExpression)) return null;
        var left = Unwrap(equal.Left);
        var right = Unwrap(equal.Right);
        if (right.ToString() == "Scribe.mode") (left, right) = (right, left);
        return left.ToString() == "Scribe.mode" && right is MemberAccessExpressionSyntax
            { Expression: IdentifierNameSyntax type } mode && type.Identifier.ValueText == "LoadSaveMode"
            ? mode.Name.Identifier.ValueText : null;
    }

    static bool ResetValue(ExpressionSyntax expr, SemanticModel model) =>
        Unwrap(expr).Kind() is SyntaxKind.DefaultExpression or SyntaxKind.DefaultLiteralExpression ||
        model.GetConstantValue(expr) is { HasValue: true, Value: null or false or 0 or 0u or 0L or 0UL or 0f or 0d or 0m };

    static bool SimpleStateCondition(ExpressionSyntax expr, SemanticModel model, ISymbol target)
    {
        bool OwnTarget(ExpressionSyntax value) => SameSymbol(model.GetSymbolInfo(Unwrap(value)).Symbol, target) &&
            OwnMember(value, target);
        expr = Unwrap(expr);
        if (expr is PrefixUnaryExpressionSyntax negation && negation.IsKind(SyntaxKind.LogicalNotExpression))
            return OwnTarget(negation.Operand);
        if (expr is BinaryExpressionSyntax comparison && comparison.Kind() is SyntaxKind.EqualsExpression or
            SyntaxKind.NotEqualsExpression or SyntaxKind.LessThanExpression or SyntaxKind.LessThanOrEqualExpression or
            SyntaxKind.GreaterThanExpression or SyntaxKind.GreaterThanOrEqualExpression)
            return OwnTarget(comparison.Left) && model.GetConstantValue(comparison.Right).HasValue ||
                OwnTarget(comparison.Right) && model.GetConstantValue(comparison.Left).HasValue;
        return OwnTarget(expr);
    }

    static bool EffectShape(InvocationExpressionSyntax call) =>
        call.Expression is MemberAccessExpressionSyntax access &&
        (access.Name.Identifier.ValueText == "AddHediff" ||
            (access.Expression.GetLastToken().ValueText == "GenSpawn" && access.Name.Identifier.ValueText == "Spawn"));

    static IEnumerable<object> RepeatRisks(
        IEnumerable<(SemanticModel model, MethodDeclarationSyntax syntax, IMethodSymbol method)> tickMethods,
        HashSet<IMethodSymbol> possibleMutations, ISymbol target)
    {
        foreach (var (model, syntax, method) in tickMethods)
        {
            if (possibleMutations.Contains(MethodDefinition(method))) continue;
            var calls = syntax.DescendantNodes(Direct).OfType<InvocationExpressionSyntax>().ToArray();
            if (calls.Any(c => model.GetSymbolInfo(c).Symbol is IMethodSymbol callee &&
                possibleMutations.Contains(MethodDefinition(callee)))) continue;
            foreach (var call in calls)
            {
                if (!EffectShape(call) || call.Parent is not ExpressionStatementSyntax ||
                    Guard(call) is not GuardMatch guard || !SimpleStateCondition(guard.Condition, model, target)) continue;
                yield return new { site = At(call), kind = "repeat_risk", member = method.ToDisplayString(),
                    message = $"{Short(call)} may repeat while the state condition permits. No direct state change was seen in this callback.",
                    guard = guard.Text, guard_kind = guard.Kind, guard_site = guard.Site };
                break;
            }
        }
    }

    static object State(CSharpCompilation compilation, Query query)
    {
        var symbols = compilation.GetSymbolsWithName(query.Field!, SymbolFilter.Member)
            .Where(s => s is IFieldSymbol or IPropertySymbol && !s.IsImplicitlyDeclared &&
                (query.Owner == null || s.ContainingType.ToDisplayString() == query.Owner)).ToArray();
        var owners = symbols.Select(s => s.ContainingType.ToDisplayString()).OrderBy(s => s).ToArray();
        var results = new List<object>();
        int unresolved = 0;
        string? storage = null;
        if (symbols.Length == 1)
        {
            var target = symbols.Single();
            storage = target.IsStatic ? "static" : "instance";
            var sources = compilation.SyntaxTrees.Select(tree => (model: compilation.GetSemanticModel(tree), root: tree.GetRoot())).ToArray();
            var mutations = new Dictionary<IMethodSymbol, Site>(SymbolEqualityComparer.Default);
            var possibleMutations = new HashSet<IMethodSymbol>(SymbolEqualityComparer.Default);
            var tickMethods = new Dictionary<IMethodSymbol, (SemanticModel, MethodDeclarationSyntax, IMethodSymbol)>(
                SymbolEqualityComparer.Default);
            foreach (var declaration in target.DeclaringSyntaxReferences)
            {
                var node = declaration.GetSyntax();
                var init = node switch {
                    VariableDeclaratorSyntax v => v.Initializer?.Value,
                    PropertyDeclarationSyntax p => p.Initializer?.Value, _ => null };
                results.Add(new { site = At(node), kind = "declaration", value = init == null ? null : Short(init),
                    lifecycle = init == null ? null : "initializer" });
            }
            foreach (var (model, root) in sources)
            {
                foreach (var name in root.DescendantNodes().OfType<IdentifierNameSyntax>())
                {
                    if (name.Identifier.ValueText != query.Field || name.Ancestors().OfType<InvocationExpressionSyntax>()
                        .Any(c => c.Expression is IdentifierNameSyntax id && id.Identifier.Text == "nameof")) continue;
                    var bound = model.GetSymbolInfo(name).Symbol;
                    if (bound == null) { unresolved++; continue; }
                    var (kind, value, transition, scribe, assigned) = Access(name, model);
                    var enclosing = model.GetEnclosingSymbol(name.SpanStart);
                    var member = enclosing?.ToDisplayString();
                    if (!SameSymbol(bound, target))
                    {
                        if (bound is IParameterSymbol or ILocalSymbol && kind is "write" or "read_write"
                            && SameSymbol(bound.ContainingType, target.ContainingType))
                            results.Add(new { site = At(name), kind = "excluded", member,
                                message = $"{member} writes a same-name {bound.Kind.ToString().ToLowerInvariant()}. {target} is unchanged by this assignment." });
                        continue;
                    }
                    var method = enclosing as IMethodSymbol;
                    var site = At(name);
                    if (method != null)
                    {
                        var definition = MethodDefinition(method);
                        if (kind is "write" or "read_write") mutations.TryAdd(definition, site);
                        if (kind is "write" or "read_write" or "ref" or "out" or "scribe") possibleMutations.Add(definition);
                        if (kind == "read" && method.Name is ("Tick" or "CompTick" or "CompTickRare" or "CompTickLong" or
                            "CompPostTick" or "GameComponentTick" or "MapComponentTick" or "WorldComponentTick") &&
                            name.Ancestors().OfType<MethodDeclarationSyntax>().FirstOrDefault() is MethodDeclarationSyntax syntax)
                            tickMethods.TryAdd(definition, (model, syntax, method));
                    }
                    var guard = Guard(name);
                    var lifecycle = Lifecycle(method);
                    var phase = LoadPhase(guard);
                    var keyStatus = scribe == null ? null : value == null ? "unresolved" :
                        KeyArgument(scribe)?.Expression.IsKind(SyntaxKind.StringLiteralExpression) == true
                            ? "literal" : "constant";
                    results.Add(new { site, kind, value, member, transition, guard = guard?.Text, guard_kind = guard?.Kind,
                        guard_site = guard?.Site, lifecycle, phase,
                        reset_candidate = (lifecycle != null || phase != null) && assigned != null && ResetValue(assigned, model)
                            ? true : (bool?)null,
                        key_status = keyStatus });
                }
            }

            var mutatorNames = mutations.Keys.Select(m => m.Name).ToHashSet(StringComparer.Ordinal);
            foreach (var (model, root) in sources)
            {
                results.AddRange(BackingLinks(model, root, target));
                if (mutations.Count == 0) continue;
                foreach (var call in root.DescendantNodes().OfType<InvocationExpressionSyntax>())
                {
                    var name = call.Expression is MemberBindingExpressionSyntax binding
                        ? binding.Name.Identifier.ValueText : CallName(call);
                    if (!mutatorNames.Contains(name) || model.GetSymbolInfo(call).Symbol is not IMethodSymbol callee ||
                        !mutations.TryGetValue(MethodDefinition(callee), out var related)) continue;
                    var guard = Guard(call);
                    results.Add(new { site = At(call), kind = "caller",
                        member = model.GetEnclosingSymbol(call.SpanStart)?.ToDisplayString(),
                        callee = callee.ToDisplayString(), transition = Short(call), related,
                        guard = guard?.Text, guard_kind = guard?.Kind, guard_site = guard?.Site });
                }
            }
            results.AddRange(RepeatRisks(tickMethods.Values, possibleMutations, target));
        }
        return new { owners, results, unresolved, storage };
    }
}
