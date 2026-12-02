cmake_minimum_required(VERSION 3.20)
set(FW "${CMAKE_CURRENT_SOURCE_DIR}/../..")
set(KCONFIG_ROOT "${FW}/app/Kconfig")
list(APPEND DTS_ROOT "${FW}/tests/peripherals" "${FW}/app")
set(DTC_OVERLAY_FILE "${FW}/app/bench-virtual.overlay;${CMAKE_CURRENT_SOURCE_DIR}/screen.overlay")
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(inky_replay C)

set(POCKETPET_REGISTER_FIXTURES ON)
add_subdirectory("${FW}/app" tag)
target_include_directories(app PRIVATE "${FW}/app/src")
target_sources(app PRIVATE replay.c)
set_source_files_properties("${FW}/app/src/main.c" PROPERTIES COMPILE_DEFINITIONS "main=boot_tag")
foreach(func bt_enable bt_conn_get_dst bt_conn_ref bt_conn_unref bt_conn_get_info
             bt_le_adv_start bt_le_adv_stop settings_load_subtree
             bt_gatt_is_subscribed bt_gatt_notify_cb)
    target_link_options(app PUBLIC "-Wl,--wrap=${func}")
endforeach()
