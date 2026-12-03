# 把分发版铺到 D:\燧镜。
# 只覆盖程序自己的文件：用户的数据（设置、模组列表、情报缓存、壁纸、音乐、模组数据）
# 一律不动。以前用 robocopy /MIR 整目录镜像，源里那份默认 config.json 会把用户设置顶掉，
# 目标里多出来的 art / mods_data / 音乐数据 还会被当成多余文件删掉。
param(
    [string]$Src = "$PSScriptRoot\分发版\燧镜",
    [string]$Dst = "D:\燧镜"
)

$ErrorActionPreference = "Stop"

# 这些名字在源和目标里都跳过：要么是用户数据，要么是运行时才生成的东西
$skipNames = @(
    "config.json", "mod_state.json", "delta_cache.json", "steam_names.json",
    "logs", "cache", "art", "分享", "音乐数据", "mods_data", "mods", "replays"
)

Get-ChildItem $Src -Force | Where-Object { $skipNames -notcontains $_.Name } | ForEach-Object {
    $target = Join-Path $Dst $_.Name
    if ($_.PSIsContainer) {
        robocopy $_.FullName $target /E /NFL /NDL /NJH /NJS /NP | Out-Null
    }
    else {
        Copy-Item $_.FullName $target -Force
    }
}

if ($LASTEXITCODE -ge 8) { throw "robocopy 失败：$LASTEXITCODE" }
"部署完成：$Dst（用户数据未改动）"
