"""Layered language identification.

Layers (strongest first):
  1. explicit fence label            2. file extension          3. shebang
  4. language-specific syntax patterns (weighted)
  5. lexical / structural heuristics (brace style, indentation blocks, statement terminators,
     tag density, SQL keyword shape, real parsers for JSON/Python as *weak* evidence)
  6. confidence scoring with a margin penalty when two languages score similarly
The optional local-LLM layer lives in ``llm_assist`` and is applied by the analyzer afterwards.

Nothing here executes or compiles code. The Python and JSON checks use ``ast.parse`` /
``json.loads`` which only parse.
"""
from __future__ import annotations

import ast
import json
import math
import re
from dataclasses import dataclass

from .languages import alias_to_language, extension_to_language, OUTPUT_LABELS
from .models import CodeLanguage as L, DetectionMethod, LanguageDetection
from .prose import prose_ratio

UNKNOWN_THRESHOLD = 0.40       # below this the language is reported as unknown
MAX_SCAN_CHARS = 120_000       # content scoring looks at most at this much text
MAX_LINE_CHARS = 500           # feature scanning clips each line (keeps every regex effectively linear)
_F = re.MULTILINE
_LINE_SPLIT = re.compile(r"\r\n|\n|\r")


@dataclass(frozen=True)
class _Feat:
    name: str
    rx: re.Pattern[str]
    weight: float


def _f(name: str, pattern: str, weight: float, flags: int = 0) -> _Feat:
    return _Feat(name, re.compile(pattern, flags | _F), weight)


# Patterns are deliberately line-bounded ([^\n]) to avoid catastrophic backtracking.
_FEATURES: dict[L, tuple[_Feat, ...]] = {
    L.PYTHON: (
        _f("def_signature", r"^[ \t]*(?:async[ \t]+)?def[ \t]+\w+[ \t]*\([^\n]*\)[ \t]*(?:->[^\n:]+)?:[ \t]*(?:#[^\n]*)?$", 4.5),
        _f("class_colon", r"^[ \t]*class[ \t]+\w+(?:\([^\n]*\))?[ \t]*:[ \t]*$", 3.5),
        _f("import_statement", r"^[ \t]*(?:from[ \t]+[\w.]+[ \t]+import[ \t]+[^\n;]+|import[ \t]+[\w.]+(?:[ \t]*,[ \t]*[\w.]+)*(?:[ \t]+as[ \t]+\w+)?)[ \t]*$", 3.0),
        _f("block_header", r"^[ \t]*(?:if|elif|else|for|while|try|except|finally|with)\b[^\n{};]*:[ \t]*(?:#[^\n]*)?$", 3.0),
        _f("print_call", r"(?<![\w.])print[ \t]*\(", 3.2),
        _f("elif", r"\belif\b", 3.0),
        _f("main_guard", r"__name__[ \t]*==[ \t]*['\"]__main__['\"]", 5.0),
        _f("self_attr", r"\bself\.\w+", 2.5),
        _f("py_literals", r"\b(?:None|True|False)\b", 1.2),
        _f("fstring", r"\bf(?:\"[^\"\n]*\{[^}\n]+\}[^\"\n]*\"|'[^'\n]*\{[^}\n]+\}[^'\n]*')", 2.5),
        _f("for_in", r"^[ \t]*for[ \t]+\w+(?:[ \t]*,[ \t]*\w+)*[ \t]+in[ \t]+[^\n{};]+:", 3.0),
        _f("range_len", r"\b(?:range|len|enumerate|zip|isinstance)[ \t]*\(", 1.4),
        _f("input_call", r"(?<![\w.])input[ \t]*\(", 1.6),
        _f("docstring", r"\"\"\"|'''", 1.5),
        _f("lambda", r"\blambda\b[^\n:]*:", 2.0),
        _f("hash_comment", r"^[ \t]*#(?![ \t]*(?:include|define|pragma|ifn?def|endif|else|region|!/))[^\n]*$", 0.6),
        _f("repl_prompt", r"^>>>[ \t]", 4.0),
        _f("decorator", r"^[ \t]*@\w+(?:\.\w+)*(?:\([^\n]*\))?[ \t]*$", 1.2),
        _f("py_with_open", r"\bwith[ \t]+open\(", 3.0),
        _f("py_return_colon_none", r"\bpass\b[ \t]*$", 1.5),
    ),
    L.JAVASCRIPT: (
        _f("const_let", r"\b(?:const|let)[ \t]+[\w$]+[ \t]*(?:=|;|,)", 3.0),
        _f("var_decl", r"\bvar[ \t]+[\w$]+[ \t]*=", 2.0),
        _f("function_kw", r"\bfunction[ \t]*\*?[ \t]*[\w$]*[ \t]*\(", 3.5),
        _f("arrow", r"(?:\([^\n()]*\)|\b[\w$]+)[ \t]*=>", 3.0),
        _f("console", r"\bconsole\.(?:log|error|warn|info|table)[ \t]*\(", 4.5),
        _f("dom", r"\b(?:document|window)\.[A-Za-z]\w*", 3.0),
        _f("require", r"\brequire[ \t]*\([ \t]*['\"]", 3.0),
        _f("module_exports", r"\bmodule\.exports\b|\bexports\.\w+[ \t]*=", 3.0),
        _f("es_import", r"^[ \t]*import[ \t]+[^\n;]*[ \t]+from[ \t]+['\"][^'\"\n]+['\"]", 3.0),
        _f("es_export", r"^[ \t]*export[ \t]+(?:default|const|let|function|class|async)\b", 2.5),
        _f("strict_eq", r"[^=!<>]===[^=]|!==", 2.2),
        _f("async_await", r"\basync[ \t]+(?:function|\()|\bawait[ \t]+[\w$(]", 1.8),
        _f("promise", r"\.then[ \t]*\(|\bnew[ \t]+Promise\b|\bPromise\.(?:all|resolve)\b", 2.0),
        _f("json_api", r"\bJSON\.(?:parse|stringify)\b", 2.0),
        _f("events", r"\baddEventListener[ \t]*\(|\bgetElementById[ \t]*\(|\bquerySelector(?:All)?[ \t]*\(", 3.5),
        _f("template_literal", r"`[^`\n]*\$\{[^}\n]+\}[^`\n]*`", 2.2),
        _f("undefined", r"\bundefined\b|\btypeof\b", 1.2),
        _f("js_class", r"^[ \t]*class[ \t]+\w+(?:[ \t]+extends[ \t]+\w+)?[ \t]*\{", 1.5),
        _f("semicolon_call", r"\)[ \t]*;[ \t]*$", 0.4),
        _f("setTimeout", r"\b(?:setTimeout|setInterval|fetch)[ \t]*\(", 1.8),
    ),
    L.TYPESCRIPT: (
        _f("type_annotation", r"[\w)\]][ \t]*:[ \t]*(?:string|number|boolean|any|void|unknown|never|object)\b(?:\[\])?", 4.0),
        _f("interface", r"^[ \t]*(?:export[ \t]+)?interface[ \t]+\w+(?:<[^>\n]{0,80}>)?[ \t]*(?:extends[ \t]+[^\n{]+)?\{", 4.5),
        _f("type_alias", r"^[ \t]*(?:export[ \t]+)?type[ \t]+\w+(?:<[^>\n]{0,80}>)?[ \t]*=", 4.5),
        _f("enum_ts", r"^[ \t]*(?:export[ \t]+)?(?:const[ \t]+)?enum[ \t]+\w+[ \t]*\{", 1.5),
        _f("generic_array", r"\b(?:Array|Promise|Record|Map|Set|Partial|Readonly)<[^>\n]{1,80}>", 2.0),
        _f("as_cast", r"\)[ \t]+as[ \t]+\w+|\w[ \t]+as[ \t]+(?:string|number|any|const|unknown)\b", 2.0),
        _f("access_modifier", r"\b(?:private|public|protected|readonly)[ \t]+\w+[ \t]*[:?(]", 2.5),
        _f("return_type", r"\)[ \t]*:[ \t]*(?:string|number|boolean|void|any|Promise<[^>\n]{0,80}>|\w+\[\])[ \t]*(?:=>|\{)", 3.0),
        _f("optional_param", r"\w\?[ \t]*:[ \t]*\w+", 2.0),
        _f("ts_implements", r"\bimplements[ \t]+\w+", 1.0),
    ),
    L.POWERSHELL: (
        _f("cmdlet", r"\b(?:Get|Set|New|Remove|Write|Read|Invoke|Start|Stop|Add|Test|Select|Where|ForEach|Out|Import|Export|Install|Clear|Copy|Move|Rename|Format|Measure|Sort|Join|Split|Compare|Enable|Disable|Restart|Resolve|ConvertTo|ConvertFrom)-[A-Z][A-Za-z]+", 5.0),
        _f("ps_var_assign", r"^[ \t]*\$[A-Za-z_]\w*[ \t]*(?:=|\+=|-=)", 2.2),
        _f("ps_automatic", r"\$_\b|\$PSVersionTable|\$env:\w+|\$PSScriptRoot|\$args\b|\$true\b|\$false\b|\$null\b", 3.0),
        _f("ps_param", r"^[ \t]*param[ \t]*\(|\[Parameter\(|\[CmdletBinding", 3.5),
        _f("ps_typed", r"\[(?:string|int|bool|switch|array|datetime|double|hashtable|pscustomobject)\][ \t]*\$", 3.5),
        _f("ps_pipeline", r"\|[ \t]*(?:Where-Object|ForEach-Object|Select-Object|Sort-Object|Out-\w+|Format-\w+|%|\?)\b", 4.0),
        _f("ps_operators", r"[ \t]-(?:eq|ne|gt|lt|ge|le|like|notlike|match|notmatch|contains|in|and|or|not)\b", 3.0),
        _f("ps_hash", r"@\{|@\(", 1.5),
        _f("ps_params_flags", r"[ \t]-(?:Path|Name|ErrorAction|Force|Recurse|Filter|Value|ComputerName|Verbose)\b", 2.5),
        _f("ps_function_dash", r"^[ \t]*function[ \t]+[A-Za-z]+-[A-Za-z]+", 3.0),
        _f("ps_foreach", r"\bforeach[ \t]*\([ \t]*\$\w+[ \t]+in[ \t]+", 4.0),
        _f("ps_comment_block", r"<#|#>", 3.0),
    ),
    L.BASH: (
        _f("shebang_sh", r"\A#![^\n]*\b(?:ba|z|da|k)?sh\b", 7.0),
        _f("shell_cmd", r"^[ \t]*(?:sudo[ \t]+)?(?:echo|cd|ls|grep|sed|awk|cat|chmod|chown|mkdir|rm|cp|mv|export|source|apt|apt-get|yum|dnf|brew|curl|wget|tar|touch|kill|pwd|ssh|scp|git|docker|npm|pip|systemctl|find|head|tail|sort|uniq|xargs|read|unset|alias|trap)\b[ \t]+[^\n]*$", 2.4),
        _f("bash_if", r"^[ \t]*(?:if|elif)[ \t]+\[\[?[ \t]|^[ \t]*(?:if|elif)[ \t]+(?:!?[ \t]*)?(?:test|grep|command)\b", 4.0),
        _f("bash_keywords", r"^[ \t]*(?:fi|done|esac|then)[ \t]*(?:#[^\n]*)?$|;[ \t]*(?:then|do)\b|\bdo[ \t]*$", 3.5),
        _f("bash_for", r"^[ \t]*for[ \t]+\w+[ \t]+in[ \t]+[^\n]*;?[ \t]*(?:do)?[ \t]*$", 2.5),
        _f("cmd_subst", r"\$\([ \t]*[^\n()]+\)", 2.5),
        _f("var_expand", r"\"\$\{?\w+\}?\"|\$\{\w+[^}\n]*\}|\$[0-9@#?]", 2.0),
        _f("bash_assign", r"^[ \t]*[A-Za-z_]\w*=[^\s=][^\n]*$", 2.5),
        _f("redirect", r">[ \t]*/dev/null|2>&1|&>|>>[ \t]*\S", 4.0),
        _f("prompt_line", r"^[ \t]*\$[ \t]+[a-z][^\n]*$", 3.0),
        _f("pipe_chain", r"[ \t]\|[ \t]*[a-z]+\b", 1.2),
        _f("and_chain", r"[ \t]&&[ \t]", 1.5),
        _f("func_def_sh", r"^[ \t]*(?:function[ \t]+\w+|\w+[ \t]*\([ \t]*\))[ \t]*\{", 1.5),
    ),
    L.BATCH: (
        _f("echo_off", r"^[ \t]*@echo[ \t]+off\b", 8.0),
        _f("batch_cmds", r"^[ \t]*@?(?:set|rem|goto|pause|cls|setlocal|endlocal|call|exit|pushd|popd)\b[ \t]*[^\n]*$", 2.5),
        _f("percent_vars", r"%[A-Za-z_]\w*%|%~?[0-9]", 3.0),
        _f("batch_label", r"^:[A-Za-z_]\w*[ \t]*$", 3.0),
        _f("batch_if", r"^[ \t]*if[ \t]+(?:not[ \t]+)?(?:exist|errorlevel|defined|\"%)", 4.0),
    ),
    L.C: (
        _f("include_h", r"^[ \t]*#[ \t]*include[ \t]*[<\"][\w/.]+\.h[>\"]", 5.0),
        _f("main_c", r"\bint[ \t]+main[ \t]*\([^\n)]*\)", 4.0),
        _f("c_stdlib", r"\b(?:printf|scanf|malloc|calloc|realloc|free|sizeof|fprintf|sprintf|strlen|strcpy|strcmp|fopen|fclose|puts|getchar|memcpy|memset)[ \t]*\(", 3.5),
        _f("c_decl", r"^[ \t]*(?:static[ \t]+|const[ \t]+|unsigned[ \t]+)*(?:int|char|float|double|void|long|short|size_t|FILE)[ \t]+\**[ \t]*\w+[ \t]*(?:\(|=|;|\[)", 2.5),
        _f("typedef_struct", r"\btypedef\b|\bstruct[ \t]+\w+[ \t]*\{|\benum[ \t]+\w*[ \t]*\{", 2.5),
        _f("define", r"^[ \t]*#[ \t]*(?:define|ifndef|ifdef|endif|pragma|undef)\b", 2.0),
        _f("ptr_arrow", r"\w->\w", 1.2),
        _f("fmt_spec", r"\"[^\"\n]*%[-0-9.]*[dsfcuxlg][^\"\n]*\"", 2.0),
        _f("return_zero", r"\breturn[ \t]+0;", 1.5),
        _f("c_null", r"\bNULL\b", 1.5),
    ),
    L.CPP: (
        _f("include_std", r"^[ \t]*#[ \t]*include[ \t]*<(?:iostream|vector|string|map|set|algorithm|memory|fstream|sstream|cmath|unordered_map|unordered_set|array|thread|functional|cstdio|cstdlib|cstring|queue|stack|deque|list|numeric|chrono|utility|iomanip|optional|variant|mutex)>", 6.0),
        _f("std_ns", r"\bstd::\w+", 4.5),
        _f("cout_cin", r"\bcout[ \t]*<<|\bcin[ \t]*>>|\bcerr[ \t]*<<", 4.5),
        _f("using_std", r"\busing[ \t]+namespace[ \t]+std\b", 5.0),
        _f("template", r"\btemplate[ \t]*<", 4.5),
        _f("modern_kw", r"\b(?:nullptr|constexpr|noexcept|decltype|static_cast|dynamic_cast|reinterpret_cast)\b", 3.0),
        _f("auto_kw", r"\bauto[ \t]+[&*]?\w+[ \t]*=", 1.8),
        _f("cpp_class", r"^[ \t]*class[ \t]+\w+(?:[ \t]*:[ \t]*(?:public|private|protected)[ \t]+\w+)?[ \t]*\{?[ \t]*$", 2.5),
        _f("access_label", r"^[ \t]*(?:public|private|protected)[ \t]*:[ \t]*$", 3.0),
        _f("virtual", r"\b(?:virtual|override)\b", 2.0),
        _f("scope_op", r"\b\w+::\w+", 1.2),
        _f("endl", r"\bendl\b", 2.0),
        _f("new_delete", r"\bdelete(?:\[\])?[ \t]+\w+[ \t]*;", 1.5),
    ),
    L.JAVA: (
        _f("main_java", r"\bpublic[ \t]+static[ \t]+void[ \t]+main[ \t]*\([ \t]*String", 8.0),
        _f("class_decl", r"^[ \t]*(?:public|private|protected)?[ \t]*(?:abstract[ \t]+|final[ \t]+|static[ \t]+)*(?:class|interface|enum)[ \t]+\w+", 3.0),
        _f("sysout", r"\bSystem\.(?:out|err)\.print(?:ln|f)?[ \t]*\(", 6.0),
        _f("java_import", r"^[ \t]*import[ \t]+(?:static[ \t]+)?java(?:x)?\.[\w.*]+;", 6.0),
        _f("package_decl", r"^[ \t]*package[ \t]+[\w.]+;", 3.5),
        _f("method_decl", r"\b(?:public|private|protected)[ \t]+(?:static[ \t]+)?(?:final[ \t]+)?[\w<>\[\],]+[ \t]+\w+[ \t]*\(", 2.5),
        _f("string_array", r"\bString[ \t]*\[\]|\bString\.format\b", 2.0),
        _f("java_new", r"\bnew[ \t]+[A-Z]\w*(?:<[^>\n]{0,80}>)?[ \t]*\(", 1.4),
        _f("annotation", r"^[ \t]*@(?:Override|Test|Autowired|Deprecated|FunctionalInterface|SuppressWarnings)\b", 4.0),
        _f("extends_impl", r"\b(?:extends|implements)[ \t]+[A-Z]\w*", 2.0),
        _f("java_collections", r"\b(?:ArrayList|HashMap|LinkedList|HashSet|List|Map|Set)<[^>\n]{0,80}>", 2.5),
        _f("throws", r"\bthrows[ \t]+[A-Z]\w+", 2.5),
        _f("java_types", r"\b(?:boolean|Integer|Double|StringBuilder|Scanner)\b", 1.2),
    ),
    L.CSHARP: (
        _f("using_system", r"^[ \t]*using[ \t]+System(?:\.[\w.]+)?;", 6.0),
        _f("console_cs", r"\bConsole\.(?:WriteLine|Write|ReadLine|ReadKey)[ \t]*\(", 6.0),
        _f("namespace_cs", r"^[ \t]*namespace[ \t]+[\w.]+[ \t]*(?:\{|;)?[ \t]*$", 3.0),
        _f("main_cs", r"\bstatic[ \t]+(?:async[ \t]+)?(?:void|int|Task)[ \t]+Main[ \t]*\(", 5.0),
        _f("get_set", r"\{[ \t]*get;[ \t]*(?:private[ \t]+)?set;[ \t]*\}", 6.0),
        _f("foreach_cs", r"\bforeach[ \t]*\([ \t]*(?:var|\w+(?:<[^>\n]{0,80}>)?)[ \t]+\w+[ \t]+in[ \t]", 4.0),
        _f("cs_types", r"\b(?:string|bool|var|decimal)[ \t]+\w+[ \t]*(?:=|;)", 1.0),
        _f("cs_list", r"\b(?:List|Dictionary|IEnumerable)<[^>\n]{0,80}>", 1.8),
        _f("linq", r"\.(?:Where|Select|OrderBy|ToList|FirstOrDefault|Any)\([^\n]*=>", 3.0),
        _f("cs_attr", r"^[ \t]*\[(?:Serializable|HttpGet|HttpPost|Fact|TestMethod|Required)\b", 3.0),
    ),
    L.GO: (
        _f("package_go", r"^package[ \t]+\w+[ \t]*$", 5.0),
        _f("func_go", r"^[ \t]*func[ \t]+(?:\([ \t]*\w+[ \t]+\*?\w+[ \t]*\)[ \t]*)?\w+[ \t]*\(", 5.0),
        _f("short_decl", r"\b\w+(?:,[ \t]*\w+)*[ \t]*:=[ \t]*", 2.0),
        _f("fmt", r"\bfmt\.(?:Println|Printf|Sprintf|Print|Errorf|Fprintf)[ \t]*\(", 6.0),
        _f("go_import", r"^import[ \t]*(?:\(|\")", 3.0),
        _f("go_kw", r"\bgo[ \t]+func\b|\bdefer[ \t]+\w|\bchan[ \t]+\w+|\bgo[ \t]+\w+\(|\bmake\([ \t]*(?:\[\]|map|chan)", 3.5),
        _f("go_var", r"\bvar[ \t]+\w+[ \t]+(?:int|string|bool|float64|\[\]\w+|map\[)", 3.0),
        _f("go_err", r"\bif[ \t]+err[ \t]*!=[ \t]*nil\b", 4.5),
    ),
    L.RUST: (
        _f("fn_rs", r"^[ \t]*(?:pub[ \t]+)?(?:async[ \t]+)?fn[ \t]+\w+[ \t]*(?:<[^>\n]{0,80}>)?[ \t]*\(", 5.0),
        _f("let_mut", r"\blet[ \t]+mut[ \t]+\w+", 5.0),
        _f("let_typed", r"\blet[ \t]+\w+[ \t]*:[ \t]*[&\w<>\[\]]+[ \t]*=", 3.5),
        _f("println_macro", r"\b(?:println|print|eprintln|format|vec|panic|assert_eq|assert)![ \t]*[(\[]", 6.0),
        _f("use_std", r"^[ \t]*use[ \t]+(?:std|crate|self|super)::", 5.0),
        _f("rust_kw", r"\bimpl(?:<[^>\n]{0,80}>)?[ \t]+\w+|\bpub[ \t]+(?:fn|struct|enum|mod)\b|\bmatch[ \t]+[^\n{]+\{|&mut[ \t]+\w|\b(?:Vec|Option|Result|Box|String)<", 3.0),
        _f("rust_types", r"\b(?:i32|u32|i64|u64|usize|isize|f64|f32|u8|i8)\b", 3.0),
        _f("rust_ctor", r"::new\(\)|\.unwrap\(\)|\.expect\(|\bSome\(|\bNone\b|\bOk\(|\bErr\(", 2.0),
        _f("rust_ret", r"\)[ \t]*->[ \t]*[\w&<>:\[\]]+[ \t]*\{", 2.5),
        _f("rust_derive", r"#\[derive\(", 5.0),
    ),
    L.PHP: (
        _f("php_open", r"<\?php|<\?=", 9.0),
        _f("php_var", r"\$[A-Za-z_]\w*[ \t]*=[^=]", 1.3),
        _f("php_this", r"\$this->\w+", 4.0),
        _f("php_echo", r"\becho[ \t]+[\"'$]", 2.0),
        _f("php_array", r"\barray[ \t]*\(|\[[ \t]*['\"]\w+['\"][ \t]*=>", 2.5),
        _f("php_func", r"\bfunction[ \t]+\w+[ \t]*\([ \t]*(?:\$|\))", 3.5),
        _f("php_foreach", r"\bforeach[ \t]*\([ \t]*\$\w+[ \t]+as\b", 5.0),
        _f("php_scope", r"\$\w+->\w+\(|\bself::|\bstatic::|\\[A-Z]\w+\\", 1.5),
        _f("php_super", r"\$_(?:GET|POST|SERVER|SESSION|COOKIE|REQUEST)\b", 5.0),
    ),
    L.RUBY: (
        _f("def_rb", r"^[ \t]*def[ \t]+\w+[?!]?(?:\([^\n)]*\))?[ \t]*$", 3.5),
        _f("end_kw", r"^[ \t]*end[ \t]*$", 4.0),
        _f("puts", r"(?<![\w.])puts[ \t]+\S", 3.0),
        _f("require_rb", r"^[ \t]*require(?:_relative)?[ \t]+['\"]", 2.5),
        _f("block_params", r"\bdo[ \t]*\|[\w,\t ]+\|", 4.5),
        _f("ivar", r"@\w+[ \t]*(?:=|\|\|=)", 2.2),
        _f("attr", r"^[ \t]*attr_(?:accessor|reader|writer)\b", 5.0),
        _f("each_do", r"\.(?:each|map|select|times)[ \t]+(?:do\b|\{[ \t]*\|)", 3.5),
        _f("class_rb", r"^[ \t]*(?:class|module)[ \t]+[A-Z]\w*(?:[ \t]*<[ \t]*[\w:]+)?[ \t]*$", 3.0),
        _f("elsif", r"\belsif\b|\bunless\b", 3.0),
        _f("nil", r"\bnil\b", 1.4),
        _f("interp", r"#\{[^}\n]+\}", 2.5),
        _f("symbol", r"(?<![:\w]):[a-z_]\w*[ \t]*=>|\w:[ \t]+:[a-z_]\w*", 1.5),
    ),
    L.HTML: (
        _f("doctype", r"<!DOCTYPE[ \t]+html", 9.0, re.IGNORECASE),
        _f("html_root", r"<html\b|</html>|<head\b|<body\b", 5.0, re.IGNORECASE),
        _f("html_tags", r"</?(?:div|span|p|a|ul|ol|li|table|tr|td|th|h[1-6]|title|meta|link|script|style|form|input|button|img|section|header|footer|nav|br|label|select|option|textarea|main|article|iframe)\b[^<>\n]*>", 2.2, re.IGNORECASE),
        _f("closing_tags", r"</\w+>", 1.2),
        _f("html_attrs", r"\b(?:class|id|href|src|style|alt|type|name|value|placeholder|onclick)[ \t]*=[ \t]*\"[^\"\n]*\"", 2.0),
        _f("comment_html", r"<!--", 1.5),
    ),
    L.CSS: (
        _f("rule_open", r"^[ \t]*[.#\w:\[*>~+][^{}\n;()]{0,80}\{[ \t]*\n[ \t]*[a-z-]+[ \t]*:[^\n]*;", 4.5),
        _f("one_line_rule", r"^[ \t]*[.#\w:\[*][^{}\n;]{0,80}\{[ \t]*[\w-]+[ \t]*:[^{}\n]*\}[ \t]*$", 5.0),
        _f("css_decl", r"^[ \t]+[a-z-]+[ \t]*:[ \t]*[^;{}\n\"]+;[ \t]*$", 2.5),
        _f("at_rule", r"^[ \t]*@(?:media|import|font-face|keyframes|charset|supports)\b", 5.0),
        _f("css_props", r"\b(?:color|background(?:-color)?|margin|padding|font-size|font-family|display|border|width|height|flex|grid|position|text-align|z-index|opacity)[ \t]*:", 2.5),
        _f("hex_color", r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?\b[ \t]*;", 1.8),
        _f("css_units", r"\b\d+(?:\.\d+)?(?:px|em|rem|vh|vw|%)[ \t;]", 1.5),
    ),
    L.SQL: (
        _f("select_from_upper", r"\bSELECT\b[^\n;]*?\bFROM\b", 6.0),
        _f("select_from_shape", r"\bselect[ \t]+(?:\*|[\w.]+(?:[ \t]+as[ \t]+\w+)?(?:[ \t]*,[ \t]*[\w.]+(?:[ \t]+as[ \t]+\w+)?)*|(?:count|sum|avg|min|max)\([^)\n]*\))[ \t]+from[ \t]+\w+", 5.0, re.IGNORECASE),
        _f("insert_into", r"\bINSERT[ \t]+INTO[ \t]+\w+", 6.0, re.IGNORECASE),
        _f("update_set", r"\bUPDATE[ \t]+\w+[ \t]+SET[ \t]+\w+[ \t]*=", 6.0, re.IGNORECASE),
        _f("delete_from", r"\bDELETE[ \t]+FROM[ \t]+\w+", 6.0, re.IGNORECASE),
        _f("ddl", r"\b(?:CREATE|ALTER|DROP)[ \t]+(?:OR[ \t]+REPLACE[ \t]+)?(?:TABLE|INDEX|VIEW|DATABASE|SCHEMA|TRIGGER)\b", 6.0, re.IGNORECASE),
        _f("clauses", r"\b(?:WHERE|GROUP[ \t]+BY|ORDER[ \t]+BY|HAVING|(?:LEFT|RIGHT|INNER|OUTER|FULL)?[ \t]*JOIN|LIMIT[ \t]+\d+|VALUES[ \t]*\()\b", 1.2),
        _f("sql_upper_kw", r"\b(?:PRIMARY[ \t]+KEY|FOREIGN[ \t]+KEY|NOT[ \t]+NULL|VARCHAR|INTEGER|AUTO_INCREMENT|DISTINCT|UNION)\b", 2.5),
        _f("sql_comment", r"^[ \t]*--[ \t][^\n]*$", 0.4),
    ),
    L.XML: (
        _f("xml_decl", r"<\?xml[ \t]", 9.0),
        _f("xml_ns", r"\bxmlns(?::\w+)?[ \t]*=", 3.0),
        _f("xml_tags", r"<\w+(?::\w+)?(?:[ \t]+[\w:-]+=\"[^\"\n]*\")*[ \t]*/?>", 0.9),
        _f("xml_close", r"</\w+(?::\w+)?>", 0.7),
    ),
    L.YAML: (
        _f("yaml_doc", r"\A---[ \t]*$", 3.0),
        _f("yaml_keys", r"^[ \t]*[A-Za-z_][\w-]*:(?:[ \t]+[^\n]*)?$", 1.1),
        _f("yaml_list", r"^[ \t]*-[ \t]+[\w\"'][^\n]*$", 1.0),
    ),
}

_SHEBANG_RX = re.compile(r"\A#![ \t]*(?:/usr/bin/env[ \t]+)?(\S*?)(?:[ \t]|$)([^\n]*)")
_SHEBANG_MAP = (("python", L.PYTHON), ("node", L.JAVASCRIPT), ("deno", L.TYPESCRIPT), ("pwsh", L.POWERSHELL),
                ("powershell", L.POWERSHELL), ("bash", L.BASH), ("zsh", L.BASH), ("/sh", L.BASH),
                ("env sh", L.BASH), ("ruby", L.RUBY), ("php", L.PHP))

_JS_FAMILY_BONUS_TS = 0.9  # JS evidence also counts for TypeScript, slightly discounted


def _count(feature: _Feat, text: str) -> int:
    n = 0
    for _ in feature.rx.finditer(text):
        n += 1
        if n >= 6:
            break
    return n


def _gain(feature: _Feat, hits: int) -> float:
    return feature.weight * (1.0 + 0.3 * (min(hits, 5) - 1)) if hits else 0.0


def _structure_stats(text: str) -> dict[str, float]:
    lines = [ln for ln in text.split("\n") if ln.strip()]
    n = max(1, len(lines))
    semi = sum(1 for ln in lines if ln.rstrip().endswith(";"))
    brace = sum(1 for ln in lines if ln.rstrip().endswith("{") or ln.strip() == "}" or ln.strip().startswith("}"))
    colon = sum(1 for ln in lines if ln.rstrip().endswith(":") and not ln.strip().startswith(("//", "#", "*")))
    indented = sum(1 for ln in lines if ln.startswith(("    ", "\t", "  ")))
    return {"semi": semi / n, "brace": brace / n, "colon": colon / n, "indent": indented / n, "lines": float(n)}


def _json_score(text: str) -> float:
    stripped = text.strip()
    if not stripped or stripped[0] not in "{[" or len(stripped) > MAX_SCAN_CHARS:
        return 0.0
    try:
        value = json.loads(stripped)
    except (ValueError, RecursionError):
        # Near-JSON: quoted keys with colons and a bracket start/end.
        if re.search(r"\"[^\"\n]+\"[ \t]*:", stripped) and stripped[-1] in "}]":
            return 3.0
        return 0.0
    if isinstance(value, (dict, list)) and value:
        return 10.0
    return 1.5 if isinstance(value, (dict, list)) else 0.0


def _python_parses(text: str) -> bool:
    """True when the text is valid Python containing at least one real statement. Parse only."""
    if len(text) > MAX_SCAN_CHARS:
        return False
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, (ast.Name, ast.Constant)):
            continue  # bare words / literals ("Hello") are not evidence of Python
        return True
    return False


def score_languages(text: str) -> tuple[dict[L, float], dict[L, list[str]]]:
    """Raw evidence score per language (higher is stronger) plus the matching feature names."""
    sample = "\n".join(ln[:MAX_LINE_CHARS] for ln in _LINE_SPLIT.split(text[:MAX_SCAN_CHARS]))
    scores: dict[L, float] = {}
    evidence: dict[L, list[str]] = {}
    for lang, feats in _FEATURES.items():
        total = 0.0
        names: list[str] = []
        for feat in feats:
            hits = _count(feat, sample)
            if hits:
                total += _gain(feat, hits)
                names.append(feat.name)
        scores[lang] = total
        evidence[lang] = names

    js = scores[L.JAVASCRIPT]
    # TypeScript inherits JavaScript evidence, but only when real TS syntax is present.
    ts_specific = scores[L.TYPESCRIPT]
    scores[L.TYPESCRIPT] = ts_specific + (js * _JS_FAMILY_BONUS_TS if ts_specific >= 3.0 else 0.0)
    # C++ inherits (half of) C evidence; C loses to C++-only syntax.
    cpp_specific = scores[L.CPP]
    if cpp_specific >= 4.0:
        scores[L.CPP] = cpp_specific + scores[L.C] * 0.6
        scores[L.C] *= 0.25
    elif scores[L.C] > 0:
        scores[L.CPP] = cpp_specific + scores[L.C] * 0.3

    stats = _structure_stats(sample)
    # Statement terminators and braces argue against Python/Ruby/Batch; colons+indent argue for Python.
    if stats["semi"] >= 0.3 and stats["lines"] >= 2:
        scores[L.PYTHON] = max(0.0, scores[L.PYTHON] - 3.0 * stats["semi"] * 2)
        scores[L.RUBY] = max(0.0, scores[L.RUBY] - 2.0)
    elif stats["lines"] == 1 and sample.rstrip().endswith(";"):
        scores[L.PYTHON] = max(0.0, scores[L.PYTHON] - 1.5)
    if stats["brace"] >= 0.2:
        scores[L.PYTHON] = max(0.0, scores[L.PYTHON] - 2.0)
    if stats["colon"] >= 0.12 and stats["indent"] >= 0.3 and stats["brace"] < 0.1:
        scores[L.PYTHON] += 2.0
        evidence[L.PYTHON].append("colon_blocks")
    # Cross-family disambiguation: "$var =" is PowerShell/PHP; bash assignment has no spaces.
    if scores[L.PHP] >= 9.0:
        scores[L.POWERSHELL] *= 0.3
        scores[L.BASH] *= 0.3
    if scores[L.POWERSHELL] >= 5.0:
        scores[L.BASH] *= 0.5

    # Real parsers as weak/moderate evidence.
    jscore = _json_score(text)
    if jscore:
        scores[L.JSON] = jscore
        evidence[L.JSON] = ["json_structure"]
        scores[L.JAVASCRIPT] = max(0.0, scores[L.JAVASCRIPT] - 1.0)
        scores[L.CSS] = 0.0
        scores[L.YAML] = 0.0
    else:
        scores[L.JSON] = 0.0
    if _python_parses(text):
        scores[L.PYTHON] += 2.0
        evidence[L.PYTHON].append("ast_parses")
    # Markup must not be diluted by embedded script/style evidence.
    if scores[L.HTML] >= 5.0:
        scores[L.CSS] *= 0.2
        scores[L.JAVASCRIPT] *= 0.4
        scores[L.XML] *= 0.2
    # XML vs HTML: only keep XML with a declaration or without html-only tags.
    if scores[L.XML] < 9.0 and scores[L.HTML] >= 3.0:
        scores[L.XML] = 0.0
    # YAML is weak by nature and easily confused with "Note: ..." prose; scale it down.
    if scores[L.YAML] and not (text.lstrip().startswith("---") or stats["lines"] >= 4):
        scores[L.YAML] = 0.0
    scores[L.YAML] *= 0.8
    return scores, evidence


def _confidence(top: float, second: float) -> float:
    if top <= 0:
        return 0.0
    base = 1.0 - math.exp(-top / 4.2)
    margin = (top - second) / top
    return max(0.0, min(0.97, base * (0.5 + 0.5 * margin)))


def _shebang_language(text: str) -> L | None:
    m = _SHEBANG_RX.match(text)
    if not m:
        return None
    line = text.split("\n", 1)[0].lower()
    for needle, lang in _SHEBANG_MAP:
        if needle in line:
            return lang
    return None


def detect_language(source: str, *, fence_label: str = "", filename: str = "") -> LanguageDetection:
    """Identify the language of ``source``. Never raises for any str input."""
    scores, evidence = score_languages(source)
    ranked = sorted(((lang, s) for lang, s in scores.items() if s > 0), key=lambda p: p[1], reverse=True)
    top_lang, top = ranked[0] if ranked else (L.UNKNOWN, 0.0)
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    content_conf = _confidence(top, second)
    prose = prose_ratio(source)
    alts = tuple((lang, round(_confidence(s, top), 3)) for lang, s in ranked[1:4] if _confidence(s, top) >= 0.1)
    looks_prose = prose >= 0.6 and content_conf < 0.75

    label = (fence_label or "").strip().lower()
    if label and label in OUTPUT_LABELS:
        return LanguageDetection(L.UNKNOWN, 0.0, DetectionMethod.NONE, evidence=("output_label:" + label,))

    declared: tuple[L, str] | None = alias_to_language(label) if label else None
    method = DetectionMethod.FENCE_LABEL
    if declared is None and filename:
        declared = extension_to_language(filename)
        method = DetectionMethod.FILE_EXTENSION
    if declared is not None:
        lang, other = declared
        own = scores.get(lang, 0.0)
        # A strong, contradicting content signal overrides a sloppy label (e.g. ```python on JS).
        if lang is not L.OTHER and top_lang is not lang and top >= 8.0 and own <= 1.0 and content_conf >= 0.65:
            return LanguageDetection(top_lang, min(0.8, content_conf), DetectionMethod.CONTENT_OVERRIDE,
                                     evidence=tuple(evidence[top_lang]) + (f"label_mismatch:{label or filename}",),
                                     alternatives=((lang, 0.2),), looks_like_prose=False)
        conf = 0.98 if own >= 3.0 else 0.93
        if lang is L.OTHER:
            conf = 0.9
        tag = f"label:{label}" if method is DetectionMethod.FENCE_LABEL else f"extension:{filename}"
        ev = (tag,) + tuple(evidence.get(lang, ()))
        return LanguageDetection(lang, conf, method, language_label=other, evidence=ev, alternatives=alts,
                                 looks_like_prose=looks_prose and own < 3.0)

    shebang = _shebang_language(source)
    if shebang is not None:
        return LanguageDetection(shebang, 0.97, DetectionMethod.SHEBANG, evidence=("shebang",), alternatives=alts)

    if top_lang is L.UNKNOWN or content_conf < UNKNOWN_THRESHOLD:
        return LanguageDetection(L.UNKNOWN, min(content_conf, 0.39), DetectionMethod.NONE,
                                 evidence=tuple(evidence.get(top_lang, ())), alternatives=alts,
                                 looks_like_prose=looks_prose)
    return LanguageDetection(top_lang, content_conf, DetectionMethod.CONTENT,
                             evidence=tuple(evidence[top_lang]), alternatives=alts,
                             looks_like_prose=looks_prose)
