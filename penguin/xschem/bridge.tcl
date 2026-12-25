# SPDX-License-Identifier: GPL-3.0-or-later
# File messages in a per-session directory. Never evaluate their contents.
namespace eval ::penguin {
    variable dir $::env(PENGUIN_BRIDGE)
    variable design [file normalize [xschem get schname]]
    variable previous {}
    variable dirty -1
}

proc ::penguin::send {name message} {
    variable dir
    set path [file join $dir $name]
    set f [open $path.tmp w]
    fconfigure $f -encoding utf-8
    puts -nonewline $f $message
    close $f
    file rename -force $path.tmp $path
}

proc ::penguin::instance {name} {
    foreach row [split [xschem instance_list] "\n"] {
        set id [lindex $row 0]
        if {$id eq $name} {return [list $id 1]}
        set expanded [split [lindex [xschem expandlabel $id] 0] ,]
        set i [lsearch -exact $expanded $name]
        if {$i >= 0} {return [list $id [expr {$i + 1}]]}
    }
    error "Unknown instance $name"
}

proc ::penguin::navigate {value} {
    set path [split $value /]
    set wanted [lrange $path 0 end-1]
    set here [split [string trim [xschem get sch_path] .] .]
    while {$here ne $wanted && [llength $here]} {
        if {[xschem get modified]} {error "Unsaved edits"}
        xschem go_back
        set here [lrange $here 0 end-1]
    }
    foreach name [lrange $wanted [llength $here] end] {
        if {[xschem get modified]} {error "Unsaved edits"}
        lassign [instance $name] id index
        xschem unselect_all
        xschem select instance $id
        if {![xschem descend $index]} {error "Cannot enter $name"}
        xschem unselect_all
    }
    return [lindex $path end]
}

proc ::penguin::focus_pin {name pin} {
    if {[catch {lassign [instance $name] id bit}]} {
        # Port bundles are expanded by Penguin in the natural Xschem order.
        if {![regexp {^(.*)\[([0-9]+)\]$} $name -> port index]} {error "Unknown pin $name.$pin"}
        lassign [instance $port] id bit
        set bit [expr {$index + 1}]
    }
    set coord [xschem instance_pin_coord $id name $pin]
    if {[llength $coord] != 3} {error "Unknown pin $name.$pin"}
    lassign $coord _ x y
    set nets [split [lindex [xschem expandlabel [xschem instance_net $id $pin]] 0] ,]
    set net [lindex $nets [expr {[llength $nets] == 1 ? 0 : $bit - 1}]]
    xschem unselect_all
    xschem select instance $id
    xschem unhilight_all
    if {$net ne ""} {xschem hilight_netname $net}
    if {[llength [info commands winfo]]} {
        xschem zoom_box [expr {$x - 80}] [expr {$y - 80}] [expr {$x + 80}] [expr {$y + 80}]
        xschem redraw
    }
}

proc ::penguin::probe_pin {name pin} {
    variable design
    variable dir
    variable previous
    if {![file isdirectory $dir] || [xschem get modified]} return
    if {[file normalize [xschem get schname 0]] ne $design} return
    set prefix [string map {. /} [string range [xschem get sch_path] 1 end]]
    focus_pin $name $pin
    set previous [selection]
    send to-klayout "T$prefix$name.$pin"
}

proc ::penguin::menu_pins {menu} {
    $menu delete 0 end
    set ids [xschem selected_set]
    if {[llength $ids] != 1 || [xschem get modified]} {
        $menu add command -label "Select one instance in a saved schematic" -state disabled
        return
    }
    set id [lindex $ids 0]
    set names [split [lindex [xschem expandlabel $id] 0] ,]
    set symbol [lindex [xschem instance_coord $id] 1]
    set kind [xschem getprop symbol $symbol type]
    foreach pin [xschem instance_pins $id] {
        if {$kind in {ipin opin iopin} && [llength $names] == 1} {
            set bits [split [lindex [xschem expandlabel [xschem instance_net $id $pin]] 0] ,]
            if {[llength $bits] > 1} {
                # Match _records()'s synthetic port IDs by position. The
                # displayed net bit may be descending or non-contiguous.
                set i 0
                foreach bit $bits {
                    set name [format {%s[%d]} $id $i]
                    $menu add command -label "$id · $bit" -command [list ::penguin::probe_pin $name $pin]
                    incr i
                }
                continue
            }
        }
        foreach name $names {
            $menu add command -label "$name · $pin" -command [list ::penguin::probe_pin $name $pin]
        }
    }
}

proc ::penguin::selection {} {
    set instances [xschem selected_set]
    set wires [xschem selected_wire]
    set prefix [string map {. /} [string range [xschem get sch_path] 1 end]]
    if {![llength $wires] && [llength $instances] > 1} {
        # Xschem's selection order is incidental. Never evaluate an ID as Tcl.
        set paths {}
        foreach id [lsort $instances] {
            if {[regexp {[/\r\n]} $id]} {return {}}
            lappend paths $prefix$id
        }
        return M[join $paths "\n"]
    }
    if {[llength $instances] + [llength $wires] != 1} {return {}}
    # Keep the local name (including "#") and let Penguin apply port maps.
    set net [xschem resolved_net]
    if {[llength $wires] && [lindex $wires 0] ne ""} {
        set net [lindex $wires 0]
    } elseif {$net ne "" && [llength $instances]} {
        set nodes [xschem instance_nodemap [lindex $instances 0]]
        if {[llength $nodes] == 3} {set net [lindex $nodes 2]}
    }
    if {$net ne ""} {
        set bits [split [lindex [xschem expandlabel $net] 0] ,]
        if {[llength $bits] > 1} {
            set targets [lmap bit $bits {string cat $prefix [string map {% %25 / %2F} $bit]}]
            return B[join $targets "\n"]
        }
        return N$prefix[string map {% %25 / %2F} $net]
    }
    if {[llength $instances]} {return I$prefix[lindex $instances 0]}
    return {}
}

proc ::penguin::update {} {
    variable dir
    variable design
    variable previous
    variable dirty
    set request [file join $dir raise]
    if {[file exists $request]} {
        file delete $request
        wm deiconify .
        raise .
    }
    if {[file normalize [xschem get schname 0]] ne $design} {return}
    set modified [xschem get modified]
    if {$dirty ne $modified} {
        send modified $modified
        set dirty $modified
    }
    set incoming [file join $dir to-xschem]
    if {$modified} {
        # A selection queued just before an edit refers to the old pin map.
        file delete $incoming [file join $dir to-klayout]
        set previous [selection]
        return
    }
    if {[file exists $incoming]} {
        # Claim this update. A concurrent replacement remains for the next tick.
        file rename -force $incoming $incoming.reading
        set f [open $incoming.reading r]
        fconfigure $f -encoding utf-8
        set data [read $f]
        close $f
        file delete $incoming.reading
        set command [string index $data 0]
        set payload [string range $data 1 end]
        if {$command eq "M"} {
            set paths [split $payload "\n"]
            set parents [lsort -unique [lmap path $paths {lrange [split $path /] 0 end-1}]]
            if {[llength $parents] != 1 || [llength $paths] < 2} {error "Invalid selection scope"}
            navigate [lindex $paths 0]
            set ids {}
            foreach path $paths {
                lappend ids [lindex [instance [lindex [split $path /] end]] 0]
            }
            xschem unselect_all
            xschem unhilight_all
            foreach id [lsort -unique $ids] {xschem select instance $id}
            if {[llength [info commands winfo]]} {xschem zoom_selected}
            set previous [selection]
            return
        }
        set value [navigate $payload]
        if {$command eq "N"} {
            set value [string map {%2F / %25 %} $value]
            xschem unselect_all
            xschem unhilight_all
            if {$value ne ""} {
                xschem hilight_netname $value
                if {[llength [info commands winfo]]} {xschem zoom_hilighted}
            }
            set previous [selection]
        } elseif {$command eq "I"} {
            xschem unselect_all
            xschem unhilight_all
            xschem select instance [lindex [instance $value] 0]
            if {[llength [info commands winfo]]} {xschem zoom_selected}
            # Only user selections should move the layout viewport.
            set previous [selection]
        } elseif {$command eq "T"} {
            set split [string last . $value]
            focus_pin [string range $value 0 [expr {$split - 1}]] [string range $value [expr {$split + 1}] end]
            # Do not echo the containing instance or whole bus back to the
            # layout and replace the user's more specific pin selection.
            set previous [selection]
        }
    }
    set selected [selection]
    if {$selected ne $previous} {
        if {$selected ne ""} {
            send to-klayout $selected
        } elseif {[string index $previous 0] eq "M"} {
            send to-klayout C
        }
        set previous $selected
    }
}

proc ::penguin::tick {} {
    variable dir
    if {![file isdirectory $dir]} return
    if {[catch {update} message] && [file isdirectory $dir]} {
        puts stderr "Penguin cross-probe: $message"
    }
    after 150 ::penguin::tick
}
if {[llength [info commands winfo]] && [winfo exists .menubar]} {
    menu .menubar.penguin -tearoff 0 -postcommand [list ::penguin::menu_pins .menubar.penguin]
    .menubar add cascade -label Penguin -menu .menubar.penguin
}
::penguin::tick
