cmake_minimum_required(VERSION 3.20)
project(slogic16u3_mcp VERSION 0.5.0 LANGUAGES C CXX)
set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
find_package(PkgConfig REQUIRED)
pkg_check_modules(LIBUSB REQUIRED IMPORTED_TARGET libusb-1.0>=1.0.24)
pkg_check_modules(GLIB REQUIRED IMPORTED_TARGET glib-2.0)
find_package(Threads REQUIRED)
if(WIN32)
    pkg_check_modules(ZLIB REQUIRED IMPORTED_TARGET zlib)
    add_library(ZLIB::ZLIB ALIAS PkgConfig::ZLIB)
else()
    find_package(ZLIB REQUIRED)
endif()

# Keep the official core byte-identical; the CLI is the only adapter.
set(SLOGIC_DIR ${CMAKE_CURRENT_SOURCE_DIR}/third_party/libslogic)
add_library(slogic_core STATIC
    ${SLOGIC_DIR}/slogic.c ${SLOGIC_DIR}/slogic_data.c
    ${SLOGIC_DIR}/slogic_usb.c ${SLOGIC_DIR}/slogic8u2.c
    ${SLOGIC_DIR}/slogic16u3.c ${SLOGIC_DIR}/slogic32u3.c)
target_include_directories(slogic_core PUBLIC ${SLOGIC_DIR})
target_link_libraries(slogic_core PUBLIC PkgConfig::LIBUSB Threads::Threads)
if(NOT WIN32)
    target_link_libraries(slogic_core PUBLIC m)
endif()
set(ATK_DIR ${CMAKE_CURRENT_SOURCE_DIR}/third_party/atkdl16)
add_library(atk_core STATIC
    ${ATK_DIR}/src/protocol.cpp ${ATK_DIR}/src/rx_parser.cpp ${ATK_DIR}/src/rle.cpp
    ${ATK_DIR}/src/device.cpp ${ATK_DIR}/src/usb_transport.cpp ${ATK_DIR}/src/capability.cpp
    ${ATK_DIR}/src/capture.cpp ${ATK_DIR}/src/sample_store.cpp)
target_compile_features(atk_core PUBLIC cxx_std_17)
target_include_directories(atk_core PUBLIC ${ATK_DIR}/include)
target_link_libraries(atk_core PUBLIC PkgConfig::LIBUSB Threads::Threads)
add_subdirectory(third_party/dsview)
add_executable(slogic-cli native/main.c native/sipeed.c native/atk.cpp native/dslogic.cpp)
target_link_libraries(slogic-cli PRIVATE slogic_core atk_core dsview_core)
add_custom_command(TARGET slogic-cli POST_BUILD
    COMMAND ${CMAKE_COMMAND} -E copy_directory ${CMAKE_CURRENT_SOURCE_DIR}/third_party/dsview/res
            $<TARGET_FILE_DIR:slogic-cli>/dslogic-res)
if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(slogic-cli PRIVATE -Wall -Wextra -Werror)
endif()

include(CTest)
if(BUILD_TESTING)
    add_executable(slogic-native-tests tests/native_test.c)
    target_link_libraries(slogic-native-tests PRIVATE slogic_core)
    add_executable(atk-native-tests tests/atk_native_test.cpp)
    target_link_libraries(atk-native-tests PRIVATE atk_core)
    add_executable(dslogic-native-tests tests/dslogic_native_test.cpp)
    target_compile_features(dslogic-native-tests PRIVATE cxx_std_17)
    add_test(NAME atk-buffer-contract COMMAND atk-native-tests)
    add_test(NAME dslogic-buffer-contract COMMAND dslogic-native-tests)
    # assert-based checks must run in Release builds too.
    if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
        target_compile_options(slogic-native-tests PRIVATE -UNDEBUG)
        target_compile_options(atk-native-tests PRIVATE -UNDEBUG)
        target_compile_options(dslogic-native-tests PRIVATE -UNDEBUG)
    endif()
    add_test(NAME native-data-contract COMMAND slogic-native-tests)
endif()
install(TARGETS slogic-cli RUNTIME DESTINATION bin)
install(DIRECTORY third_party/dsview/res/ DESTINATION bin/dslogic-res)
