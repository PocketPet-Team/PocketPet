cmake_minimum_required(VERSION 3.20.0)

# The Inky QEMU replay imports this directory to exercise the same application.
if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
    find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
    project(pocketpet_app LANGUAGES C)
endif()

# The portable cores are shared with the host replays in ../host.
set(POCKETPET_CORE_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../core)

target_include_directories(app PRIVATE ${POCKETPET_CORE_DIR} ${POCKETPET_CORE_DIR}/wire/include
                                     ${POCKETPET_CORE_DIR}/care/include)
target_sources(app PRIVATE
    ${POCKETPET_CORE_DIR}/tag.c
    ${POCKETPET_CORE_DIR}/tag_queue.c
    ${POCKETPET_CORE_DIR}/wire/wire.c
    src/main.c
    src/pet_service.c
    ${POCKETPET_CORE_DIR}/pet_state.c
    ${POCKETPET_CORE_DIR}/adv_policy.c
    ${POCKETPET_CORE_DIR}/marker.c
    ${POCKETPET_CORE_DIR}/sync_policy.c
)
if(NOT CONFIG_POCKETPET_COMPANION)
    target_sources(app PRIVATE ${POCKETPET_CORE_DIR}/press_filter.c)
endif()
target_sources_ifdef(CONFIG_POCKETPET_PPK2_MARKERS app PRIVATE src/markers.c)
if(CONFIG_POCKETPET_COMPANION)
    target_sources(app PRIVATE src/companion.c src/pairing.c ${POCKETPET_CORE_DIR}/care/pet_care.c)
    target_sources_ifdef(CONFIG_POCKETPET_WATCHDOG app PRIVATE src/watchdog.c)
    if(CONFIG_POCKETPET_BAG_WATCH)
        set(first_gap_ms ${CONFIG_POCKETPET_BAG_MIN_GAP_MS})
        if(CONFIG_POCKETPET_MOTION_POLL)
            # The first qualifying pair must be a whole number of polls apart.
            set(period_ms ${CONFIG_POCKETPET_MOTION_POLL_MS})
            math(EXPR first_gap_ms "((${first_gap_ms} + ${period_ms} - 1) / ${period_ms}) * ${period_ms}")
        endif()
        if(first_gap_ms LESS_EQUAL CONFIG_POCKETPET_BAG_WINDOW_MS)
            target_compile_definitions(app PRIVATE POCKETPET_HAS_BAG_SERVICE)
            target_sources(app PRIVATE src/bag_service.c ${POCKETPET_CORE_DIR}/care/bag_watch.c)
        endif()
    endif()
endif()

target_sources_ifdef(CONFIG_POCKETPET_PANEL app PRIVATE src/panel.c ${POCKETPET_CORE_DIR}/display_policy.c)
target_sources_ifdef(CONFIG_POCKETPET_MEMORY_LCD app PRIVATE src/memory_lcd.c src/panel_guard.c)
if(CONFIG_POCKETPET_MEMORY_LCD AND CONFIG_BOARD_POCKETPET_COMPACT_REVA)
    target_sources(app PRIVATE src/reva_spim.c)
    target_link_options(app PUBLIC "-Wl,--wrap=nrfx_spim_abort")
endif()
target_sources_ifdef(CONFIG_POCKETPET_MOTION_SLEEP app PRIVATE src/motion_sleep.c)
if(CONFIG_POCKETPET_INKY)
    target_include_directories(app PRIVATE ../assets/black-cat)
    target_sources(app PRIVATE src/inky_view.c ../assets/black-cat/inky.c)
endif()
target_sources_ifdef(CONFIG_POCKETPET_MOTOR app PRIVATE src/motor.c)
target_sources_ifdef(CONFIG_POCKETPET_HAPTIC_INTERLOCK app PRIVATE src/motor_checkpoint.c)
if(CONFIG_POCKETPET_MOTION)
    if(NOT EXISTS "${BMA400_API_DIR}/bma400.c")
        message(FATAL_ERROR "Set BMA400_API_DIR to the pinned Bosch BMA400 SensorAPI checkout")
    endif()
    target_include_directories(app PRIVATE "${BMA400_API_DIR}")
    target_sources(app PRIVATE src/motion.c "${BMA400_API_DIR}/bma400.c")
endif()
# The CI overlay's emulated I2C controller needs both register backends.
option(POCKETPET_REGISTER_FIXTURES "Simulate bench I2C devices on the virtual overlay" OFF)
if(POCKETPET_REGISTER_FIXTURES)
    target_include_directories(app PRIVATE "${BMA400_API_DIR}")
    target_sources(app PRIVATE ../tests/peripherals/registers.c)
endif()
