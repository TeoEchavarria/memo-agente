#!/usr/bin/env bash
# E5 · Tablero de prueba para el proyecto compartido (docs/compartido.md).
#
# Uso:
#   scripts/prueba_compartido.sh crear     <owner/repo> <numero-proyecto> [owner-del-proyecto]
#   scripts/prueba_compartido.sh reasignar <owner/repo> <numero-issue> <agente-destino>
#
# `crear` abre 6 issues en <owner/repo>, les pone etiquetas `agente:<id>` y los agrega al proyecto v2 en la columna Ready:
#   1-2 `agente:mac` · 3-4 `agente:pc-auxiliar` · 5 sin asignar · 6 `agente:mac` (se reasigna a mitad con `reasignar`).
# `reasignar` cambia la etiqueta `agente:*` de un issue (escenario «reasignación en caliente»).
#
# Requisitos: `gh` con sesión (`gh auth login`) y scopes `repo` y `project` (`gh auth refresh -s project`).
# Usa un repo de pruebas: los agentes abrirán PR reales sobre estos issues.
# No lee ni escribe tokens: todo pasa por la sesión de `gh`.
set -euo pipefail

uso() { sed -n '3,6p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 1 ] || uso
cmd=$1; shift

etiquetas() {   # crea (o actualiza) las etiquetas de agente en el repo
  local repo=$1
  gh label create "agente:mac" --repo "$repo" --color 1f6feb --description "La trabaja la instancia mac" --force >/dev/null
  gh label create "agente:pc-auxiliar" --repo "$repo" --color 8957e5 --description "La trabaja la instancia pc-auxiliar" --force >/dev/null
  gh label create "prueba-compartido" --repo "$repo" --color cccccc --description "Ticket de prueba E5" --force >/dev/null
}

crear() {
  [ $# -ge 2 ] || uso
  local repo=$1 num=$2 powner=${3:-${1%%/*}}
  command -v gh >/dev/null || { echo "Falta gh (https://cli.github.com)" >&2; exit 1; }
  etiquetas "$repo"

  local pid fid oid
  pid=$(gh project view "$num" --owner "$powner" --format json --jq .id)
  fid=$(gh project field-list "$num" --owner "$powner" --format json --jq '.fields[] | select(.name=="Status") | .id')
  oid=$(gh project field-list "$num" --owner "$powner" --format json \
        --jq '.fields[] | select(.name=="Status") | .options[] | select(.name=="Ready") | .id')
  if [ -z "$fid" ] || [ -z "$oid" ]; then
    echo "El proyecto $powner/$num no tiene el campo Status con la opción Ready. Créala en GitHub (o ajusta 'estados' en la fuente) y repite." >&2
    exit 1
  fi

  local sello; sello=$(date -u +%Y%m%d-%H%M)
  # n|etiqueta|título
  local tickets=(
    "1|agente:mac|E5 prueba 1 (mac)"
    "2|agente:mac|E5 prueba 2 (mac)"
    "3|agente:pc-auxiliar|E5 prueba 3 (pc-auxiliar)"
    "4|agente:pc-auxiliar|E5 prueba 4 (pc-auxiliar)"
    "5||E5 prueba 5 (sin asignar)"
    "6|agente:mac|E5 prueba 6 (se reasigna a pc-auxiliar)"
  )
  echo "| # | Issue | Etiqueta |"
  echo "|---|---|---|"
  local t n et titulo cuerpo url item args
  for t in "${tickets[@]}"; do
    IFS='|' read -r n et titulo <<<"$t"
    cuerpo="Ticket de prueba del proyecto compartido (docs/compartido.md, $sello).
Tarea: crea el archivo \`pruebas/compartido-$sello-$n.md\` con una línea que diga qué instancia (AGENTE_ID) lo resolvió. Nada más."
    args=(--repo "$repo" --title "#s $titulo · $sello" --body "$cuerpo" --label prueba-compartido)
    [ -n "$et" ] && args+=(--label "$et")
    url=$(gh issue create "${args[@]}")
    item=$(gh project item-add "$num" --owner "$powner" --url "$url" --format json --jq .id)
    gh project item-edit --id "$item" --project-id "$pid" --field-id "$fid" --single-select-option-id "$oid" >/dev/null
    echo "| $n | $url | ${et:-—} |"
  done
  echo
  echo "Listo: 6 tickets en Ready. Para el escenario 5: $0 reasignar $repo <número del issue 6> pc-auxiliar"
}

reasignar() {
  [ $# -ge 3 ] || uso
  local repo=$1 issue=$2 destino=$3 viejas
  etiquetas "$repo"
  viejas=$(gh issue view "$issue" --repo "$repo" --json labels --jq '[.labels[].name | select(startswith("agente:"))] | join(",")')
  if [ -n "$viejas" ]; then
    gh issue edit "$issue" --repo "$repo" --remove-label "$viejas" --add-label "agente:$destino" >/dev/null
  else
    gh issue edit "$issue" --repo "$repo" --add-label "agente:$destino" >/dev/null
  fi
  echo "Issue #$issue: ${viejas:-sin etiqueta} → agente:$destino"
}

case "$cmd" in
  crear) crear "$@" ;;
  reasignar) reasignar "$@" ;;
  *) uso ;;
esac
