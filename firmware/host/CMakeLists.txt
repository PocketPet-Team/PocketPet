cmake_minimum_required(VERSION 3.20)
project(pocketpet_host LANGUAGES C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS OFF)

add_library(pet_state STATIC ../core/pet_state.c)
target_include_directories(pet_state PUBLIC ../core)

add_library(adv_policy STATIC ../core/adv_policy.c)
target_include_directories(adv_policy PUBLIC ../core)

add_library(marker STATIC ../core/marker.c)
target_include_directories(marker PUBLIC ../core)

add_library(sync_policy STATIC ../core/sync_policy.c)
target_include_directories(sync_policy PUBLIC ../core)

add_executable(pet_replay replay.c)
target_link_libraries(pet_replay PRIVATE pet_state)

add_executable(adv_replay adv_replay.c)
target_link_libraries(adv_replay PRIVATE adv_policy)

add_executable(marker_map marker_map.c)
target_link_libraries(marker_map PRIVATE marker)

add_executable(sync_replay sync_replay.c)
target_link_libraries(sync_replay PRIVATE sync_policy)

add_executable(tag_replay tag_replay.c ../core/tag.c ../core/tag_queue.c)
target_link_libraries(tag_replay PRIVATE pet_state adv_policy sync_policy)

include(CTest)
if(BUILD_TESTING)
    add_executable(bag_watch_test bag_watch_test.c ../core/care/bag_watch.c)
    target_include_directories(bag_watch_test PRIVATE ../core/care/include)
    add_test(NAME bag_watch_test COMMAND bag_watch_test)
    add_executable(pet_care_test pet_care_test.c ../core/care/pet_care.c)
    target_include_directories(pet_care_test PRIVATE ../core/care/include)
    add_test(NAME pet_care_test COMMAND pet_care_test)
    add_executable(display_policy_test display_policy_test.c ../core/display_policy.c)
    target_include_directories(display_policy_test PRIVATE ../core)
    add_test(NAME display_policy_test COMMAND display_policy_test)

    add_executable(press_filter_test press_filter_test.c ../core/press_filter.c)
    target_include_directories(press_filter_test PRIVATE ../core)
    add_test(NAME press_filter_test COMMAND press_filter_test)

    add_test(NAME tag_replay COMMAND tag_replay)

    add_executable(pet_state_test pet_state_test.c)
    target_link_libraries(pet_state_test PRIVATE pet_state)
    add_test(NAME pet_state_test COMMAND pet_state_test)
    add_test(NAME pet_replay COMMAND pet_replay)

    add_executable(adv_policy_test adv_policy_test.c)
    target_link_libraries(adv_policy_test PRIVATE adv_policy)
    add_test(NAME adv_policy_test COMMAND adv_policy_test)
    add_test(NAME adv_replay COMMAND adv_replay)

    add_executable(marker_test marker_test.c)
    target_link_libraries(marker_test PRIVATE marker)
    add_test(NAME marker_test COMMAND marker_test)
    # The committed manifest fragment must match what the firmware drives.
    add_test(NAME marker_map_is_current
        COMMAND ${CMAKE_COMMAND}
            -DTOOL=$<TARGET_FILE:marker_map>
            -DEXPECTED=${CMAKE_CURRENT_SOURCE_DIR}/../app/ppk2-markers.json
            -P ${CMAKE_CURRENT_SOURCE_DIR}/check_marker_map.cmake)

    add_executable(sync_policy_test sync_policy_test.c)
    target_link_libraries(sync_policy_test PRIVATE sync_policy)
    add_test(NAME sync_policy_test COMMAND sync_policy_test)
    add_test(NAME sync_replay COMMAND sync_replay)
endif()
