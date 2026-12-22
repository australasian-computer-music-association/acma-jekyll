---
title: 'MEAP: Automated Latency Compensation and DAW-Integrated Control for Heterogeneous Mechatronic Musical Ensembles'
authors:
- Alex Manning
year: 2026
type: abstract
section: Papers 4 – Agency, Sound & Mechatronics
order: 32
# Presented Tuesday 8 December 2026, 11:25am, Seminar Room 460, Building 51.
# Affiliation in the programme document: Victoria University of Wellington
---
Heterogeneous ensembles of mechatronic musical instruments (MMIs) are simultaneously hard to synchronise and hard to use. Each instrument has its own mechanical latency, and in the case of ranged instruments such as robotic bass guitars, this latency varies per note due to the distance an actuator must travel. Existing MMI control systems resolve parts of these problems but expect composers to write code or hand-tune latency constants, which effectively excludes non-technical musicians. This paper presents MEAP, a system that addresses both problems together. MEAP defines two instrument abstractions, Fixed-Set and Ranged, that let new MMIs be onboarded through an interface rather than by editing source code. An automated routine profiles every instrument's per-note latency, and the results drive ensemble-wide synchronisation. Control is delivered through three VST plugins that run inside the user's digital audio workstation (DAW) and communicate over the Open Sound Control (OSC) protocol to a server on a Raspberry Pi 4. The server manages the ensemble and applies per-note delays before forwarding MIDI to the instruments. Over a wired LAN, the maximum deviation between instrument medians falls to 4 ms, within the 12.5 ms perceptual threshold. An eleven-participant user study saw unaided task success rise from 26.5% to 91%.
