# Vivado 2025.2 / ZCU102: real native BMG library for CF2 spatial maps.
# cf_map_spatial instantiates two separate copies of these IPs, each storing
# its natural-address even/odd bins. LANES is channel packing, not spatial lanes.
# IP configuration alone is not proof of physical BRAM replication; use the
# synthesized primitive inventory in build_result.json and its hierarchy report.
# Standalone: vivado -mode batch -source create_ip.tcl
# In another project: set cf_create_ip_library_only 1; source ...; cf_create_memory_ips $root

proc cf_create_memory_ips {root} {
    set root [file normalize $root]
    if {[file tail $root] ne "channel_first" || [file tail [file dirname $root]] ne "openwifi-hw-cf2r2"} {
        error "Refusing to generate channel-first IP outside the independent project: $root"
    }
    set ipdir [file join $root ip]
    file mkdir $ipdir
    set specifications {}
    foreach width {24 1} {
        foreach depth {64 128 256 512 1024 2048 4096} {
            lappend specifications [list cf_bram${width}_d${depth} $width $depth]
        }
    }
    foreach depth {64 128 256} {
        lappend specifications [list cf_bram16_d${depth} 16 $depth]
    }
    lappend specifications [list cf_bram64_d64 64 64]
    set generated {}
    foreach spec $specifications {
        lassign $spec name width depth
        set xci [file join $ipdir $name ${name}.xci]
        if {[llength [get_ips -quiet $name]] == 0} {
            if {[file exists $xci]} {
                read_ip [list $xci]
            } else {
                create_ip -name blk_mem_gen -vendor xilinx.com -library ip -version 8.4 -module_name $name -dir $ipdir
            }
        }
        set ip [get_ips $name]
        set_property -dict [list \
            CONFIG.Interface_Type Native \
            CONFIG.Memory_Type Simple_Dual_Port_RAM \
            CONFIG.Assume_Synchronous_Clk true \
            CONFIG.Algorithm Minimum_Area \
            CONFIG.Write_Width_A $width \
            CONFIG.Write_Depth_A $depth \
            CONFIG.Read_Width_B $width \
            CONFIG.Enable_A Use_ENA_Pin \
            CONFIG.Enable_B Use_ENB_Pin \
            CONFIG.Operating_Mode_A READ_FIRST \
            CONFIG.Operating_Mode_B READ_FIRST \
            CONFIG.Use_Byte_Write_Enable false \
            CONFIG.Enable_32bit_Address false \
            CONFIG.Register_PortA_Output_of_Memory_Primitives false \
            CONFIG.Register_PortA_Output_of_Memory_Core false \
            CONFIG.Register_PortB_Output_of_Memory_Primitives false \
            CONFIG.Register_PortB_Output_of_Memory_Core false \
            CONFIG.Use_RSTA_Pin false \
            CONFIG.Use_RSTB_Pin false \
            CONFIG.Load_Init_File false \
            CONFIG.Port_A_Clock 100 \
            CONFIG.Port_B_Clock 100 \
            CONFIG.Collision_Warnings ALL] $ip
        # Use the actual generated core in global synthesis, not a black-box stub.
        set_property GENERATE_SYNTH_CHECKPOINT false [get_files [list $xci]]
        lappend generated $ip
    }
    generate_target all $generated
    export_ip_user_files -of_objects $generated -no_script -sync -force -quiet
    set report [open [file join $ipdir ip_configuration.tsv] w]
    puts $report "module\twidth\tdepth\taddress_bits\tmemory_type\twrite_mode_a\tmode_b\tprimitive_output_register_b\tcore_output_register_b\tread_latency_b"
    foreach spec $specifications {
        lassign $spec name width depth
        set ip [get_ips $name]
        set abits [expr {int(ceil(log($depth)/log(2)))}]
        set latency [get_property CONFIG.READ_LATENCY_B $ip]
        if {$latency != 1} {error "$name generated unexpected read latency $latency"}
        puts $report [join [list $name $width $depth $abits \
            [get_property CONFIG.Memory_Type $ip] [get_property CONFIG.Operating_Mode_A $ip] \
            [get_property CONFIG.Operating_Mode_B $ip] [get_property CONFIG.Register_PortB_Output_of_Memory_Primitives $ip] \
            [get_property CONFIG.Register_PortB_Output_of_Memory_Core $ip] $latency] "\t"]
    }
    close $report
    puts "CF-IP-GENERATED: [llength $generated] native BRAM cores, write A/read B, shared clock, read latency 1"
    return $generated
}

if {![info exists ::cf_create_ip_library_only]} {
    set root [file normalize [file join [file dirname [info script]] ..]]
    set project_dir [file join $root project ip_generation]
    set project_file [file join $project_dir cf_ip_generation.xpr]
    if {[file exists $project_file]} {
        open_project $project_file
    } else {
        create_project cf_ip_generation $project_dir -part xczu9eg-ffvb1156-2-e
    }
    set_property target_language Verilog [current_project]
    cf_create_memory_ips $root
    close_project
}
