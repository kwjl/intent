# One matched block-level experiment. No foundry inputs or board models.
set platform /OpenROAD-flow-scripts/flow/platforms/nangate45
set ::env(MAX_ROUTING_LAYER) metal10
set ::env(MIN_CLK_ROUTING_LAYER) metal4
set ::env(MIN_ROUTING_LAYER) metal2

proc stage {name} {
    puts "TinyChip stage $name"
    flush stdout
}
stage floorplan
read_lef $platform/lef/NangateOpenCellLibrary.tech.lef
read_lef $platform/lef/NangateOpenCellLibrary.macro.mod.lef
read_liberty $platform/lib/NangateOpenCellLibrary_typical.lib
read_verilog TinyChip.mapped.v
link_design TinyChip
read_sdc TinyChip.mapped.sdc
initialize_floorplan -die_area {0 0 500 500} -core_area {5 5 495 495} \
    -site FreePDK45_38x28_10R_NP_162NW_34O
source $platform/make_tracks.tcl
set ::env(TAP_CELL_NAME) TAPCELL_X1
source $platform/tapcell.tcl
source $platform/setRC.tcl
source $platform/fastroute.tcl
source $platform/global_connect.tcl
global_connect
source $platform/grid_strategy-M1-M4-M7.tcl
pdngen
repair_tie_fanout LOGIC0_X1/Z
repair_tie_fanout LOGIC1_X1/Z
place_pins -hor_layers metal5 -ver_layers metal6
stage placement
global_placement -density 0.55
estimate_parasitics -placement
repair_design -cap_margin 15 -slew_margin 15
detailed_placement
check_placement -verbose
write_db placed.odb
stage clock
clock_tree_synthesis -sink_clustering_enable -buf_list {CLKBUF_X3} -root_buf CLKBUF_X3
set_propagated_clock [all_clocks]
detailed_placement
estimate_parasitics -placement
repair_timing -setup
repair_timing -hold -hold_margin 0.05 -max_buffer_percent 60
detailed_placement
check_placement -verbose
global_connect
report_cts
# An unused Verilog constant can leave an empty ground net in OpenDB.
# TritonRoute rejects it. Keep every connected, wired or special net.
set zero [[ord::get_db_block] findNet zero_]
if {$zero ne "NULL" && [$zero getSigType] eq "GROUND" && ![$zero isSpecial]
    && ![llength [$zero getITerms]] && ![llength [$zero getBTerms]]
    && ![llength [$zero getSWires]] && [$zero getWire] eq "NULL"} {
    odb::dbNet_destroy $zero
}
write_db clock.odb
stage global
# The two longer-wire placements exhausted the default GRT track budget.
# Reserve fewer tracks for detailed routing. Congestion still fails the run.
if {$::env(TINY_SCHEDULE) in {fetch inorder}} {
    set_global_routing_layer_adjustment metal2-metal3 0.30
    set_global_routing_layer_adjustment metal4-metal10 0.15
}
global_route -verbose -congestion_iterations 40 -congestion_report_file congestion.rpt
estimate_parasitics -global_routing
write_db global.odb
if {[info exists ::env(REPAIR_LOADS)] && $::env(REPAIR_LOADS) eq "1"} {
    # Placement estimates can understate loading on long high-fanout nets.
    # Update the guides after resizing and buffering, before detailed routing.
    report_check_types -violators -max_capacitance -max_slew -max_fanout > before-repair.rpt
    global_route -start_incremental
    # FreePDK45 flagged long metal5 runs between block inputs and their first
    # gates. Keep the first receiver near each pin, including the CTS root feed.
    # Initialize the legalizer before OpenROAD places the new buffers.
    detailed_placement
    set block [ord::get_db_block]
    set dbu [$block getDbUnitsPerMicron]
    set core [$block getCoreArea]
    set index 0
    foreach bt [$block getBTerms] {
        if {[$bt getIoType] ne "INPUT"} {continue}
        set pin [$bt getName]
        set net [$bt getNet]
        lassign [$bt getFirstPinLocation] placed x y
        if {!$placed} {error "Missing input pin $pin"}
        set px [expr {double(max([$core xMin]+3*$dbu, min([$core xMax]-3*$dbu, $x)))/$dbu}]
        set py [expr {double(max([$core yMin]+3*$dbu, min([$core yMax]-3*$dbu, $y)))/$dbu}]
        set cell [expr {$pin eq "clock" ? "CLKBUF_X3" : "BUF_X2"}]
        puts "Buffer $pin at $px $py"
        incr index
        insert_buffer -buffer_name input_buf_$index -net_name input_net_$index \
            -net [$net getName] -buffer_cell $cell -location [list $px $py]
    }
    repair_design -cap_margin 40 -slew_margin 20
    repair_timing -hold -hold_margin 0.06 -max_buffer_percent 60
    detailed_placement
    # Only use feedback on a fresh run of the same design. Recheck each
    # driver in the live database before the incremental guide update.
    if {[info exists ::env(TINY_CHANGES)] && $::env(TINY_CHANGES) ne ""} {
        foreach {pin expected change} $::env(TINY_CHANGES) {
            lassign [split $pin /] name port
            set inst [$block findInst $name]
            if {$inst eq "NULL" || [[$inst getMaster] getName] ne $expected} {
                error "Changed driver at $pin, expected $expected"
            }
            set terminal [$inst findITerm $port]
            set net [$terminal getNet]
            if {[[$terminal getMTerm] getIoType] ne "OUTPUT" || [$net getSigType] ne "SIGNAL"} {
                error "Expected a signal driver at $pin"
            }
            if {$change eq "+BUF_X4"} {
                lassign [$inst getLocation] x y
                set point [list [expr {double($x)/$dbu}] [expr {double($y)/$dbu}]]
                insert_buffer -buffer_name loadfix_ -net_name loadfix_net_ \
                    -net [$net getName] -buffer_cell BUF_X4 -location $point
                set loads [[$terminal getNet] getITerms]
                if {[llength $loads] != 2} {error "Buffer insertion failed at $pin"}
                foreach term $loads {
                    set cell [$term getInst]
                    if {[$cell getName] ne $name && [[$cell getMaster] getName] ne "BUF_X4"} {
                        error "Unexpected receiver for $pin"
                    }
                }
            } else {
                replace_cell $name $change
                if {[[$inst getMaster] getName] ne $change} {error "Resize failed at $pin"}
            }
            puts "TinyChip change $pin $expected $change"
        }
        detailed_placement
    }
    check_placement -verbose
    global_connect
    global_route -end_incremental -congestion_iterations 40
    estimate_parasitics -global_routing
    report_check_types -violators -max_capacitance -max_slew -max_fanout > after-repair.rpt
}
report_worst_slack -min
report_worst_slack -max
stage routing
detailed_route -output_drc router.rpt -droute_end_iter 20
write_db routed.odb
set violations [drt::detailed_route_num_drvs]
puts "TinyChip violations $violations"
if {![design_is_routed]} {error "Missing signal routes"}
write_verilog -remove_cells {TAPCELL_X1} routed.v
filler_placement {FILLCELL_X32 FILLCELL_X16 FILLCELL_X8 FILLCELL_X4 FILLCELL_X2 FILLCELL_X1}
global_connect
check_placement -verbose
write_def routed.def
stage extraction
extract_parasitics -ext_model_file $platform/rcx_patterns.rules
write_spef routed.spef
read_spef routed.spef
stage timing
check_setup -verbose > constraints.rpt
report_checks -path_delay max -group_path_count 10 -digits 5 > setup.rpt
report_checks -path_delay min -group_path_count 10 -digits 5 > hold.rpt
report_check_types -violators -max_slew -max_capacitance -max_fanout > electrical.rpt
report_worst_slack -max -digits 6
report_worst_slack -min -digits 6
report_tns -max -digits 6
report_tns -min -digits 6
report_design_area
stage complete
