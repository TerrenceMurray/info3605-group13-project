#!/usr/bin/env python3
"""
Comprehensive Network Configuration Audit Script
Audits all router and VPCS configurations for IP conflicts and misconfigurations
"""

import os
import re
import ipaddress
from collections import defaultdict
from pathlib import Path

class NetworkAuditor:
    def __init__(self, project_root):
        self.project_root = Path(project_root)
        self.ip_allocations = {}  # ip -> [(device, interface, mask)]
        self.subnets = {}  # subnet -> [(device, interface, ip)]
        self.dhcp_pools = {}  # device -> [pool_configs]
        self.routing_networks = defaultdict(lambda: defaultdict(list))  # device -> protocol -> [networks]
        self.devices = {}  # device_name -> file_path
        self.conflicts = []
        self.warnings = []

    def parse_router_config(self, filepath):
        """Parse a router configuration file"""
        device_name = None
        current_interface = None
        interface_ips = {}
        dhcp_configs = []
        routing_configs = defaultdict(list)

        try:
            with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                lines = f.readlines()
        except Exception as e:
            self.warnings.append(f"Failed to read {filepath}: {e}")
            return None

        in_router_section = False
        router_protocol = None
        in_dhcp_pool = False

        for line in lines:
            line = line.strip()

            # Get hostname
            if line.startswith('hostname '):
                device_name = line.split()[1]

            # Track interface configuration
            if line.startswith('interface '):
                current_interface = line.split()[1]

            # Get interface IP
            if current_interface and line.startswith('ip address '):
                parts = line.split()
                if len(parts) >= 3 and parts[2] != 'dhcp':
                    ip_addr = parts[2]
                    netmask = parts[3] if len(parts) > 3 else None
                    if netmask:
                        interface_ips[current_interface] = (ip_addr, netmask)

            # Track routing protocol sections
            if line.startswith('router '):
                in_router_section = True
                parts = line.split()
                router_protocol = parts[1] if len(parts) > 1 else None

            # End of router section
            if in_router_section and line == '!':
                in_router_section = False
                router_protocol = None

            # Get network statements
            if in_router_section and router_protocol and line.startswith('network '):
                parts = line.split()
                if len(parts) >= 2:
                    network = parts[1]
                    wildcard = parts[2] if len(parts) > 2 else None
                    routing_configs[router_protocol].append((network, wildcard))

            # DHCP pool tracking
            if line.startswith('ip dhcp pool '):
                in_dhcp_pool = True
                pool_name = line.replace('ip dhcp pool ', '').strip()
                dhcp_configs.append({'name': pool_name, 'network': None})

            if in_dhcp_pool and line.startswith('network '):
                parts = line.split()
                if len(parts) >= 2 and dhcp_configs:
                    dhcp_configs[-1]['network'] = parts[1]
                    dhcp_configs[-1]['mask'] = parts[2] if len(parts) > 2 else None

            if in_dhcp_pool and line == '!':
                in_dhcp_pool = False

        if not device_name:
            device_name = filepath.stem.replace('_startup-config', '')

        return {
            'name': device_name,
            'type': 'router',
            'interfaces': interface_ips,
            'dhcp_pools': dhcp_configs,
            'routing': dict(routing_configs),
            'filepath': str(filepath)
        }

    def parse_vpcs_config(self, filepath):
        """Parse a VPCS configuration file"""
        device_name = None
        ip_config = None

        try:
            with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                lines = f.readlines()
        except Exception as e:
            self.warnings.append(f"Failed to read {filepath}: {e}")
            return None

        for line in lines:
            line = line.strip()

            if line.startswith('set pcname '):
                device_name = line.split()[2]

            if line.startswith('ip '):
                parts = line.split()
                if len(parts) >= 4:
                    ip_addr = parts[1]
                    gateway = parts[2]
                    cidr = parts[3]
                    ip_config = {
                        'ip': ip_addr,
                        'gateway': gateway,
                        'cidr': cidr
                    }

        if not device_name:
            device_name = filepath.parent.name

        return {
            'name': device_name,
            'type': 'vpcs',
            'ip_config': ip_config,
            'filepath': str(filepath)
        }

    def audit_all_configs(self):
        """Audit all configuration files in the project"""
        print("=" * 80)
        print("NETWORK CONFIGURATION AUDIT")
        print("=" * 80)
        print()

        # Find all config files
        cfg_files = list(self.project_root.glob('**/configs/*_startup-config.cfg'))
        vpc_files = list(self.project_root.glob('**/vpcs/*/startup.vpc'))

        print(f"Found {len(cfg_files)} router configurations")
        print(f"Found {len(vpc_files)} VPCS configurations")
        print()

        # Parse all routers
        print("Parsing router configurations...")
        router_configs = []
        for cfg_file in sorted(cfg_files):
            config = self.parse_router_config(cfg_file)
            if config:
                router_configs.append(config)
                self.devices[config['name']] = config

        print(f"Successfully parsed {len(router_configs)} routers")

        # Parse all VPCS
        print("Parsing VPCS configurations...")
        vpcs_configs = []
        for vpc_file in sorted(vpc_files):
            config = self.parse_vpcs_config(vpc_file)
            if config:
                vpcs_configs.append(config)
                self.devices[config['name']] = config

        print(f"Successfully parsed {len(vpcs_configs)} VPCS devices")
        print()

        # Build IP allocation table
        print("Building IP allocation table...")
        for device in router_configs:
            for interface, (ip, mask) in device['interfaces'].items():
                self.add_ip_allocation(device['name'], interface, ip, mask)

            # Track DHCP pools
            if device['dhcp_pools']:
                self.dhcp_pools[device['name']] = device['dhcp_pools']

            # Track routing networks
            for protocol, networks in device['routing'].items():
                self.routing_networks[device['name']][protocol] = networks

        for device in vpcs_configs:
            if device['ip_config']:
                ip_cfg = device['ip_config']
                mask = self.cidr_to_netmask(int(ip_cfg['cidr']))
                self.add_ip_allocation(device['name'], 'eth0', ip_cfg['ip'], mask)

        print(f"Total IP addresses tracked: {len(self.ip_allocations)}")
        print(f"Total subnets tracked: {len(self.subnets)}")
        print()

        # Run conflict checks
        self.check_duplicate_ips()
        self.check_subnet_overlaps()
        self.check_point_to_point_links()
        self.check_routing_statements()

        # Generate report
        self.generate_report()

    def add_ip_allocation(self, device, interface, ip, mask):
        """Add an IP allocation to tracking"""
        try:
            # Store raw allocation
            if ip not in self.ip_allocations:
                self.ip_allocations[ip] = []
            self.ip_allocations[ip].append({
                'device': device,
                'interface': interface,
                'mask': mask
            })

            # Calculate subnet
            ip_net = ipaddress.IPv4Network(f"{ip}/{mask}", strict=False)
            subnet_str = str(ip_net)

            if subnet_str not in self.subnets:
                self.subnets[subnet_str] = []
            self.subnets[subnet_str].append({
                'device': device,
                'interface': interface,
                'ip': ip
            })
        except Exception as e:
            self.warnings.append(f"Invalid IP {ip}/{mask} on {device} {interface}: {e}")

    def cidr_to_netmask(self, cidr):
        """Convert CIDR to dotted decimal netmask"""
        return str(ipaddress.IPv4Network(f"0.0.0.0/{cidr}").netmask)

    def check_duplicate_ips(self):
        """Check for duplicate IP addresses"""
        print("Checking for duplicate IP addresses...")
        duplicates = {ip: allocs for ip, allocs in self.ip_allocations.items() if len(allocs) > 1}

        for ip, allocations in duplicates.items():
            devices = [f"{a['device']} ({a['interface']})" for a in allocations]
            self.conflicts.append({
                'type': 'DUPLICATE_IP',
                'severity': 'CRITICAL',
                'ip': ip,
                'devices': devices,
                'message': f"IP {ip} is assigned to multiple devices: {', '.join(devices)}"
            })

        print(f"  Found {len(duplicates)} duplicate IP(s)")

    def check_subnet_overlaps(self):
        """Check for overlapping subnets"""
        print("Checking for subnet overlaps...")
        subnet_list = list(self.subnets.keys())
        overlaps = 0

        for i, subnet1 in enumerate(subnet_list):
            for subnet2 in subnet_list[i+1:]:
                try:
                    net1 = ipaddress.IPv4Network(subnet1)
                    net2 = ipaddress.IPv4Network(subnet2)

                    if net1.overlaps(net2) and net1 != net2:
                        devices1 = [d['device'] for d in self.subnets[subnet1]]
                        devices2 = [d['device'] for d in self.subnets[subnet2]]

                        # Check if they're in different routing domains
                        self.warnings.append({
                            'type': 'SUBNET_OVERLAP',
                            'severity': 'WARNING',
                            'subnet1': subnet1,
                            'subnet2': subnet2,
                            'devices1': devices1,
                            'devices2': devices2,
                            'message': f"Subnets {subnet1} and {subnet2} overlap"
                        })
                        overlaps += 1
                except Exception as e:
                    pass

        print(f"  Found {overlaps} subnet overlap(s)")

    def check_point_to_point_links(self):
        """Check point-to-point links for proper pairing"""
        print("Checking point-to-point links...")
        issues = 0

        for subnet_str, devices in self.subnets.items():
            try:
                subnet = ipaddress.IPv4Network(subnet_str)
                # Check for /30 links (4 addresses)
                if subnet.prefixlen == 30:
                    if len(devices) != 2:
                        device_list = [d['device'] for d in devices]
                        self.warnings.append({
                            'type': 'P2P_LINK_MISMATCH',
                            'severity': 'WARNING',
                            'subnet': subnet_str,
                            'device_count': len(devices),
                            'devices': device_list,
                            'message': f"Point-to-point subnet {subnet_str} has {len(devices)} device(s), expected 2. Devices: {', '.join(device_list)}"
                        })
                        issues += 1
            except Exception as e:
                pass

        print(f"  Found {issues} point-to-point link issue(s)")

    def check_routing_statements(self):
        """Check routing protocol network statements against actual interfaces"""
        print("Checking routing protocol statements...")
        issues = 0

        for device_name, protocols in self.routing_networks.items():
            device = self.devices.get(device_name)
            if not device or device['type'] != 'router':
                continue

            # Get all interface IPs for this device
            device_networks = set()
            for interface, (ip, mask) in device['interfaces'].items():
                try:
                    net = ipaddress.IPv4Network(f"{ip}/{mask}", strict=False)
                    device_networks.add(str(net))
                except:
                    pass

            # Check each routing protocol
            for protocol, networks in protocols.items():
                for network, wildcard in networks:
                    try:
                        if wildcard:
                            # Convert wildcard to prefix length
                            wildcard_int = int(ipaddress.IPv4Address(wildcard))
                            netmask_int = ~wildcard_int & 0xFFFFFFFF
                            netmask = ipaddress.IPv4Address(netmask_int)
                            prefix_len = ipaddress.IPv4Network(f"0.0.0.0/{netmask}").prefixlen
                            net = ipaddress.IPv4Network(f"{network}/{prefix_len}", strict=False)
                        else:
                            # RIP-style classful network
                            net = ipaddress.IPv4Network(network, strict=False)

                        # Check if this network matches any interface
                        matched = False
                        for dev_net_str in device_networks:
                            dev_net = ipaddress.IPv4Network(dev_net_str)
                            if net.overlaps(dev_net) or dev_net.subnet_of(net) or net.subnet_of(dev_net):
                                matched = True
                                break

                        if not matched:
                            self.warnings.append({
                                'type': 'INVALID_ROUTING_STATEMENT',
                                'severity': 'WARNING',
                                'device': device_name,
                                'protocol': protocol,
                                'network': f"{network} {wildcard if wildcard else ''}".strip(),
                                'message': f"{device_name}: {protocol} network statement '{network}' doesn't match any interface"
                            })
                            issues += 1
                    except Exception as e:
                        pass

        print(f"  Found {issues} routing statement issue(s)")

    def generate_report(self):
        """Generate comprehensive audit report"""
        print()
        print("=" * 80)
        print("AUDIT REPORT")
        print("=" * 80)
        print()

        # Summary
        print("SUMMARY")
        print("-" * 80)
        print(f"Total devices audited: {len(self.devices)}")
        router_count = sum(1 for d in self.devices.values() if d['type'] == 'router')
        vpcs_count = sum(1 for d in self.devices.values() if d['type'] == 'vpcs')
        print(f"  - Routers: {router_count}")
        print(f"  - VPCS: {vpcs_count}")
        print(f"Total IP addresses: {len(self.ip_allocations)}")
        print(f"Total subnets: {len(self.subnets)}")
        print(f"CRITICAL conflicts: {len(self.conflicts)}")
        print(f"WARNINGS: {len(self.warnings)}")
        print()

        # Critical conflicts
        if self.conflicts:
            print("CRITICAL CONFLICTS")
            print("-" * 80)
            for i, conflict in enumerate(self.conflicts, 1):
                print(f"{i}. [{conflict['type']}] {conflict['message']}")
            print()
        else:
            print("CRITICAL CONFLICTS: None found")
            print()

        # Warnings
        if self.warnings:
            print("WARNINGS")
            print("-" * 80)
            for i, warning in enumerate(self.warnings, 1):
                if isinstance(warning, dict):
                    print(f"{i}. [{warning['type']}] {warning['message']}")
                else:
                    print(f"{i}. {warning}")
            print()
        else:
            print("WARNINGS: None found")
            print()

        # IP Allocation Table
        print("IP ALLOCATION TABLE")
        print("-" * 80)
        print(f"{'IP Address':<18} {'Device':<15} {'Interface':<15} {'Subnet Mask'}")
        print("-" * 80)
        for ip in sorted(self.ip_allocations.keys(), key=lambda x: ipaddress.IPv4Address(x)):
            for alloc in self.ip_allocations[ip]:
                print(f"{ip:<18} {alloc['device']:<15} {alloc['interface']:<15} {alloc['mask']}")
        print()

        # Subnet Summary
        print("SUBNET SUMMARY")
        print("-" * 80)
        print(f"{'Subnet':<20} {'Devices':<10} {'Device List'}")
        print("-" * 80)
        for subnet in sorted(self.subnets.keys(), key=lambda x: ipaddress.IPv4Network(x)):
            devices = self.subnets[subnet]
            device_names = ', '.join([d['device'] for d in devices])
            print(f"{subnet:<20} {len(devices):<10} {device_names}")
        print()

        # Final verdict
        print("=" * 80)
        if not self.conflicts and not self.warnings:
            print("VERDICT: PASSED - No conflicts or issues found!")
        elif self.conflicts:
            print(f"VERDICT: FAILED - {len(self.conflicts)} CRITICAL conflict(s) found")
        else:
            print(f"VERDICT: WARNING - {len(self.warnings)} warning(s) found")
        print("=" * 80)

if __name__ == '__main__':
    project_root = Path(__file__).parent
    auditor = NetworkAuditor(project_root)
    auditor.audit_all_configs()
