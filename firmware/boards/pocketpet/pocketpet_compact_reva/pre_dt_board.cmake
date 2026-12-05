# The nRF52840 maps several peripherals to one address (power, clock and bprot
# at 0x40000000; acl and the flash controller at 0x4001e000).
list(APPEND EXTRA_DTC_FLAGS "-Wno-unique_unit_address_if_enabled")
