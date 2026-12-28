#requires -Version 7.0
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot

function Get-ProjectMarkdown([string]$Directory) {
    $excluded = '.git', '.vs', '.idea', '.worktrees', '.terraform', 'node_modules', '.next', 'bin', 'obj', 'artifacts', 'dist', 'vendor'
    foreach ($item in Get-ChildItem -LiteralPath $Directory -Force) {
        if ($item.PSIsContainer) {
            if ($item.Name -notin $excluded -and -not $item.LinkType) {
                Get-ProjectMarkdown $item.FullName
            }
        } elseif ($item.Extension -eq '.md') {
            $item
        }
    }
}

$documents = @(Get-ProjectMarkdown $root)
$checked = 0
$broken = foreach ($file in $documents) {
    $document = ConvertFrom-Markdown -LiteralPath $file.FullName
    foreach ($node in [Markdig.Syntax.MarkdownObjectExtensions]::Descendants($document.Tokens)) {
        if ($node -isnot [Markdig.Syntax.Inlines.LinkInline]) { continue }
        $path = ($node.Url -split '[?#]', 2)[0]
        if (-not $path -or $path -match '^[a-z][a-z0-9+.-]*:|^//') { continue }

        $checked++
        $base = if ($path.StartsWith('/')) { $root } else { $file.DirectoryName }
        $target = Join-Path $base ([uri]::UnescapeDataString($path.TrimStart('/')))
        if (-not (Test-Path -LiteralPath $target)) {
            $source = [IO.Path]::GetRelativePath($root, $file.FullName)
            '{0}:{1} -> {2}' -f $source, ($node.Line + 1), $node.Url
        }
    }
}

if ($broken) {
    $broken | Write-Output
    throw 'Обнаружены неработающие локальные ссылки.'
}
Write-Output ("Файлов Markdown — {0}. Локальных ссылок проверено — {1}." -f $documents.Count, $checked)
