cmake_minimum_required(VERSION 3.20)
set(KCONFIG_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../../app/Kconfig")
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(pocketpet_peripheral_test C)
set(APP_SRC "${CMAKE_CURRENT_SOURCE_DIR}/../../app/src")
target_include_directories(app PRIVATE "${BMA400_API_DIR}" "${APP_SRC}" "${APP_SRC}/../../core")
target_include_directories(app PRIVATE "${APP_SRC}/../../core/care/include")
target_sources(app PRIVATE main.c registers.c display.c "${APP_SRC}/panel.c"
    "${APP_SRC}/../../core/care/pet_care.c" "${APP_SRC}/../../core/care/bag_watch.c"
    "${APP_SRC}/../../core/display_policy.c" "${APP_SRC}/motion.c" "${APP_SRC}/motor.c"
    "${BMA400_API_DIR}/bma400.c")
target_sources(app PRIVATE "${APP_SRC}/../../core/tag.c" "${APP_SRC}/../../core/pet_state.c"
    "${APP_SRC}/../../core/adv_policy.c" "${APP_SRC}/../../core/sync_policy.c")
