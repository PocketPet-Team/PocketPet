cmake_minimum_required(VERSION 3.20.0)

find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(pocketpet_app LANGUAGES C)

# The portable cores are shared with the host replays in ../host.
set(POCKETPET_CORE_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../core)

target_include_directories(app PRIVATE ${POCKETPET_CORE_DIR} ${POCKETPET_CORE_DIR}/wire/include)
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
target_sources_ifdef(CONFIG_POCKETPET_PPK2_MARKERS app PRIVATE src/markers.c)

target_sources_ifdef(CONFIG_POCKETPET_PANEL app PRIVATE src/panel.c ${POCKETPET_CORE_DIR}/display_policy.c)
target_sources_ifdef(CONFIG_POCKETPET_MOTOR app PRIVATE src/motor.c)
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
    target_sources(app PRIVATE ../tests/peripherals/registers.c)
endif()
