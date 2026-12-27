# SPDX-License-Identifier: GPL-3.0-or-later
proc pg_si {dimension} {
    if {![regexp -nocase {^([+0-9.e-]+)([munp]?)$} $dimension -> number suffix]} {
        error "Invalid dimension $dimension"
    }
    set scale [dict get {{} 1 m 1e-3 u 1e-6 n 1e-9 p 1e-12} [string tolower $suffix]]
    return [expr {$number * $scale}]
}

# The TR-1um symbols use expr_eng(), which Xschem 3.4.7 may leave as
# literal text. Resolve just the default area/perimeter formulas in memory.
proc pg_dimensions {id kind} {
    if {$kind eq "diode"} {
        set x [pg_si [xschem translate $id @w]]
        set y [pg_si [xschem translate $id @l]]
        set attrs [list a_ratio [expr {$x * $y / 12.96e-12}] p_ratio [expr {2 * ($x + $y) / 14.4e-6}]]
    } else {
        set x [pg_si [xschem translate $id @x]]
        set y [pg_si [xschem translate $id @y]]
        set attrs {}
    }
    lappend attrs a [expr {$x * $y}] p [expr {2 * ($x + $y)}]
    foreach {key value} $attrs {
        if {[xschem getprop instance $id $key] eq ""} {
            xschem setprop instance $id $key [format %.12g $value]
        }
    }
}

# Source via --command after Xschem has loaded and netlisted the target.
# Hex-encoded fields preserve all UTF-8 names including brackets and spaces.
proc pg_export {path} {
    # The top symbol need not occur in the instance list. Xschem can use
    # a library symbol ahead of a same-named file beside the schematic.
    set symbol [file normalize [abs_sym_path [file rootname [xschem get current_name]].sym]]
    set file [open $path.header w]
    fconfigure $file -encoding utf-8
    puts -nonewline $file $symbol
    close $file
    if {[file isfile $symbol]} {
        # Copy the bytes, including when a user library supplies a symlink.
        set src [open $symbol rb]
        set dst [open $path.symbol wb]
        try {
            fcopy $src $dst
        } finally {
            close $src
            close $dst
        }
    }
    set output [open $path w]
    try {
        foreach row [split [xschem instance_list] "\n"] {
            if {[llength $row] == 0} continue
            lassign $row id symbol kind
            set path [abs_sym_path $symbol]
            set ids [lindex [xschem expandlabel $id] 0]
            set columns [list $id $symbol $kind $path $ids {*}[lrange [xschem instance_coord $id] 4 5]]
            foreach attr {model w l m x y nf} {
                lappend columns [xschem translate $id @$attr]
            }
            foreach {pin net} [lrange [xschem instance_nodemap $id] 1 end] {
                lappend columns [lindex [xschem expandlabel $pin] 0] [lindex [xschem expandlabel $net] 0]
            }
            set encoded {}
            foreach field $columns {
                lappend encoded [binary encode hex [encoding convertto utf-8 $field]]
            }
            puts $output [join $encoded "\t"]
            if {$kind in {diode polarized_capacitor}} {
                # Expressions containing .param names are resolved later in
                # the appropriate instance scope by the SPICE reader.
                catch {pg_dimensions $id $kind}
            }
        }
        # Generate the reference after sampling the resolved symbol.
        xschem netlist
        puts $output DONE
    } finally {
        close $output
    }
}
pg_export $::env(PENGUIN_EXPORT)
