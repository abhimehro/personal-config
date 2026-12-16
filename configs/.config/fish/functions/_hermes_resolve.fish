function _hermes_resolve --description "Resolve Hermes LaunchAgent label and plist (shared helper)"
    # Hermes owns this plist and may rewrite it on upgrade; the label has been stable.
    set -g _hermes_label ai.hermes.gateway
    set -g _hermes_plist "$HOME/Library/LaunchAgents/ai.hermes.gateway.plist"
    if test -f "$_hermes_plist"
        echo "$_hermes_label"
        return 0
    end
    # Auto-detect fallback: newest hermes plist in LaunchAgents
    set -l found (ls -t "$HOME/Library/LaunchAgents/"*hermes*.plist 2>/dev/null | head -1)
    if test -n "$found"
        set -g _hermes_plist "$found"
        set -g _hermes_label (basename "$found" .plist)
        echo "$_hermes_label"
        return 0
    end
    return 1
end
