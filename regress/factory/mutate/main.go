// Command mutate injects one small bug into a Go source file.
//
//	mutate list  <file.go>           print every mutation site as JSON
//	mutate apply <file.go> <site-id>  print the file with that one mutation applied
//
// Sites are numbered in a fixed walk order of the syntax tree, so the same
// file always yields the same ids. "apply" re-walks the tree and changes only
// the node whose id matches, then prints the file with go/format.
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"go/ast"
	"go/format"
	"go/parser"
	"go/token"
	"go/types"
	"os"
	"strconv"
	"strings"
)

// Site is one place a mutation can be applied.
type Site struct {
	ID          int    `json:"id"`
	Operator    string `json:"operator"`
	Line        int    `json:"line"`
	Original    string `json:"original"`
	Replacement string `json:"replacement"`
}

// Each operator swaps one token for a plausible wrong one: the kind of slip
// a human makes (off-by-one boundary, wrong sign, forgotten call).
var comparisonFlips = map[token.Token]token.Token{
	token.LSS: token.LEQ, token.LEQ: token.LSS,
	token.GTR: token.GEQ, token.GEQ: token.GTR,
	token.EQL: token.NEQ, token.NEQ: token.EQL,
}

var arithmeticSwaps = map[token.Token]token.Token{
	token.ADD: token.SUB, token.SUB: token.ADD,
	token.MUL: token.QUO, token.QUO: token.MUL,
}

// Operand order matters for these, so swapping the two sides changes the result.
var orderSensitiveOperators = map[token.Token]bool{
	token.SUB: true, token.QUO: true, token.REM: true,
	token.LSS: true, token.LEQ: true, token.GTR: true, token.GEQ: true,
}

// walker visits every candidate node in a fixed order. With targetID < 0 it
// only records sites; otherwise it mutates the node whose id == targetID.
type walker struct {
	fileSet  *token.FileSet
	sites    []Site
	targetID int
	applied  bool
	// deletedLine is the line of a deleted statement. go/format keeps it as a
	// blank line, which would point straight at the bug, so it is removed.
	deletedLine int
}

func (walker *walker) nextSite(operator string, position token.Pos, original, replacement string) bool {
	site := Site{
		ID:          len(walker.sites),
		Operator:    operator,
		Line:        walker.fileSet.Position(position).Line,
		Original:    original,
		Replacement: replacement,
	}
	walker.sites = append(walker.sites, site)
	return site.ID == walker.targetID
}

func (walker *walker) visit(node ast.Node) bool {
	switch typed := node.(type) {
	case *ast.BinaryExpr:
		originalOperator := typed.Op
		// flip_comparison: < becomes <=, == becomes !=, ...
		if flipped, ok := comparisonFlips[typed.Op]; ok {
			if walker.nextSite("flip_comparison", typed.OpPos, typed.Op.String(), flipped.String()) {
				typed.Op = flipped
				walker.applied = true
			}
		}
		// swap_arithmetic: + becomes -, * becomes /
		if swapped, ok := arithmeticSwaps[typed.Op]; ok {
			if walker.nextSite("swap_arithmetic", typed.OpPos, typed.Op.String(), swapped.String()) {
				typed.Op = swapped
				walker.applied = true
			}
		}
		// swap_operands: a - b becomes b - a, a < b becomes b < a.
		if orderSensitiveOperators[originalOperator] {
			original := types.ExprString(typed)
			swapped := &ast.BinaryExpr{X: typed.Y, Op: typed.Op, Y: typed.X}
			if walker.nextSite("swap_operands", typed.OpPos, original, types.ExprString(swapped)) {
				typed.X, typed.Y = typed.Y, typed.X
				walker.applied = true
			}
		}
	case *ast.IfStmt:
		// negate_condition: if x { ... } becomes if !(x) { ... }
		if walker.nextSite("negate_condition", typed.If, "if cond", "if !(cond)") {
			typed.Cond = &ast.UnaryExpr{Op: token.NOT, X: &ast.ParenExpr{X: typed.Cond}}
			walker.applied = true
		}
		// drop_early_return: delete the return / continue / break that ends an
		// if body with no else, so execution falls through into code it should skip.
		// The body must keep another statement: an empty `if x {}` would give the bug
		// away. A body that is only the exit is handled as a guard clause below.
		if bodyLength := len(typed.Body.List); typed.Else == nil && bodyLength > 1 {
			lastStatement := typed.Body.List[bodyLength-1]
			if exitKeyword := earlyExitKeyword(lastStatement); exitKeyword != "" &&
				walker.nextSite("drop_early_return", lastStatement.Pos(), exitKeyword, "(deleted)") {
				typed.Body.List = typed.Body.List[:bodyLength-1]
				walker.deletedLine = walker.fileSet.Position(lastStatement.Pos()).Line
				walker.applied = true
			}
		}
	case *ast.BasicLit:
		// off_by_one: integer literal n becomes n+1
		if typed.Kind == token.INT {
			value, err := strconv.Atoi(typed.Value)
			if err == nil {
				replacement := strconv.Itoa(value + 1)
				if walker.nextSite("off_by_one", typed.ValuePos, typed.Value, replacement) {
					typed.Value = replacement
					walker.applied = true
				}
			}
		}
	case *ast.BlockStmt:
		// delete_call: drop a statement that is only a function call,
		// e.g. a forgotten cache.recency.MoveToFront(node).
		kept := typed.List[:0:0]
		for _, statement := range typed.List {
			expressionStatement, isExpression := statement.(*ast.ExprStmt)
			_, isCall := func() (*ast.CallExpr, bool) {
				if !isExpression {
					return nil, false
				}
				call, ok := expressionStatement.X.(*ast.CallExpr)
				return call, ok
			}()
			if isCall && walker.nextSite("delete_call", statement.Pos(), "call statement", "(deleted)") {
				walker.deletedLine = walker.fileSet.Position(statement.Pos()).Line
				walker.applied = true
				continue
			}
			// drop_early_return, guard-clause form: delete a whole `if cond { return }`,
			// so the case it guarded runs through the main path.
			if guard, isIf := statement.(*ast.IfStmt); isIf && guard.Else == nil && len(guard.Body.List) == 1 {
				if exitKeyword := earlyExitKeyword(guard.Body.List[0]); exitKeyword != "" {
					original := fmt.Sprintf("if %s { %s }", types.ExprString(guard.Cond), exitKeyword)
					if walker.nextSite("drop_early_return", statement.Pos(), original, "(deleted)") {
						walker.deletedLine = walker.fileSet.Position(statement.Pos()).Line
						walker.applied = true
						continue
					}
				}
			}
			kept = append(kept, statement)
		}
		typed.List = kept
	}
	return true
}

// earlyExitKeyword names a statement that leaves the enclosing block early,
// or returns "" for any other statement.
func earlyExitKeyword(statement ast.Stmt) string {
	switch typed := statement.(type) {
	case *ast.ReturnStmt:
		return "return"
	case *ast.BranchStmt:
		if typed.Tok == token.CONTINUE || typed.Tok == token.BREAK {
			return typed.Tok.String()
		}
	}
	return ""
}

func main() {
	if len(os.Args) < 3 {
		fmt.Fprintln(os.Stderr, "usage: mutate list <file.go> | mutate apply <file.go> <site-id>")
		os.Exit(2)
	}
	command, path := os.Args[1], os.Args[2]

	fileSet := token.NewFileSet()
	file, err := parser.ParseFile(fileSet, path, nil, parser.ParseComments)
	if err != nil {
		fmt.Fprintln(os.Stderr, "parse:", err)
		os.Exit(1)
	}

	walker := &walker{fileSet: fileSet, targetID: -1}
	if command == "apply" {
		if len(os.Args) < 4 {
			fmt.Fprintln(os.Stderr, "apply needs a site id")
			os.Exit(2)
		}
		walker.targetID, err = strconv.Atoi(os.Args[3])
		if err != nil {
			fmt.Fprintln(os.Stderr, "bad site id:", err)
			os.Exit(2)
		}
	}
	ast.Inspect(file, walker.visit)

	switch command {
	case "list":
		encoded, _ := json.Marshal(walker.sites)
		fmt.Println(string(encoded))
	case "apply":
		if !walker.applied {
			fmt.Fprintf(os.Stderr, "no site with id %d (file has %d sites)\n", walker.targetID, len(walker.sites))
			os.Exit(1)
		}
		var formatted bytes.Buffer
		if err := format.Node(&formatted, fileSet, file); err != nil {
			fmt.Fprintln(os.Stderr, "format:", err)
			os.Exit(1)
		}
		lines := strings.Split(formatted.String(), "\n")
		if walker.deletedLine > 0 && walker.deletedLine <= len(lines) && strings.TrimSpace(lines[walker.deletedLine-1]) == "" {
			lines = append(lines[:walker.deletedLine-1], lines[walker.deletedLine:]...)
		}
		fmt.Print(strings.Join(lines, "\n"))
	default:
		fmt.Fprintln(os.Stderr, "unknown command", command)
		os.Exit(2)
	}
}
