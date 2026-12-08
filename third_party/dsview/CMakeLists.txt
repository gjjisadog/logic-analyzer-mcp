set(D libsigrok4DSL)
add_library(dsview_core STATIC
    ${D}/backend.c ${D}/dsdevice.c ${D}/error.c ${D}/hwdriver.c ${D}/lib_main.c
    ${D}/log.c ${D}/session.c ${D}/session_driver.c ${D}/std.c ${D}/strutil.c
    ${D}/trigger.c ${D}/version.c
    ${D}/hardware/common/ezusb.c ${D}/hardware/common/usb.c
    ${D}/hardware/DSL/command.c ${D}/hardware/DSL/dsl.c
    ${D}/hardware/DSL/dscope.c ${D}/hardware/DSL/dslogic.c
    ${D}/input/input.c ${D}/input/in_binary.c ${D}/input/in_vcd.c ${D}/input/in_wav.c
    ${D}/output/output.c ${D}/output/csv.c ${D}/output/gnuplot.c ${D}/output/srzip.c ${D}/output/vcd.c
    common/log/xlog.c common/minizip/ioapi.c common/minizip/unzip.c common/minizip/zip.c)
target_include_directories(dsview_core PUBLIC libsigrok4DSL common)
target_link_libraries(dsview_core PUBLIC PkgConfig::LIBUSB PkgConfig::GLIB Threads::Threads ZLIB::ZLIB)
if(WIN32)
    target_sources(dsview_core PRIVATE common/minizip/iowin32.c)
    target_link_libraries(dsview_core PRIVATE ws2_32)
else()
    target_link_libraries(dsview_core PRIVATE m)
endif()
