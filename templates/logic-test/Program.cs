// Plain checks without a test framework: exit code 0 = all passed.
using System;

namespace MyMod.Tests
{
    public static class Program
    {
        private static int failed;

        private static void Check(string name, object expected, object actual)
        {
            if (Equals(expected, actual))
                return;
            failed++;
            Console.WriteLine($"FAIL {name}: expected {expected}, got {actual}");
        }

        public static int Main()
        {
            // One line per case, boundaries first. Replace with your own logic.
            Check("empty input", 0, Calculator.Score(0));
            Check("upper bound", 100, Calculator.Score(1000));
            Console.WriteLine(failed == 0 ? "OK all checks passed" : $"{failed} check(s) failed");
            return failed == 0 ? 0 : 1;
        }
    }
}
