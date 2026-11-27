cmake_minimum_required(VERSION 3.20)
project(slogic16u3_mcp VERSION 0.1.1 LANGUAGES C)
set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
find_package(PkgConfig REQUIRED)
pkg_check_modules(LIBUSB REQUIRED IMPORTED_TARGET libusb-1.0>=1.0.24)
find_package(Threads REQUIRED)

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
add_executable(slogic-cli native/main.c)
target_link_libraries(slogic-cli PRIVATE slogic_core)
if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(slogic-cli PRIVATE -Wall -Wextra -Werror)
endif()

include(CTest)
if(BUILD_TESTING)
    add_executable(slogic-native-tests tests/native_test.c)
    target_link_libraries(slogic-native-tests PRIVATE slogic_core)
    # assert-based checks must run in Release builds too.
    if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
        target_compile_options(slogic-native-tests PRIVATE -UNDEBUG)
    endif()
    add_test(NAME native-data-contract COMMAND slogic-native-tests)
endif()
install(TARGETS slogic-cli RUNTIME DESTINATION bin)
