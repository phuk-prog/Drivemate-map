"""Network-free nationwide road-graph builder regression checks."""
import gzip
import hashlib
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_uk_roads as uk


class UkGraphTests(unittest.TestCase):
    def test_names_preserved_for_every_uk_place_and_road(self):
        self.assertEqual(uk.road_name("Birmingham"), "Birmingham")
        self.assertEqual(uk.road_name("  St John's   Road  "), "St John's Road")
        self.assertEqual(uk.road_name("A58\nNew Road|Old Road"), "A58 New Road Old Road")
        self.assertEqual(uk.road_name("M" * 200), "M" * 80)

    def test_access_and_implied_oneway(self):
        self.assertIsNone(uk.access({"motorcar":"unknown"}))
        self.assertFalse(uk.access({"access":"private"}))
        self.assertTrue(uk.access({"access":"private","motorcar":"yes"}))
        self.assertEqual(uk.direction({"highway":"motorway_link"}), "F")
        self.assertIsNone(uk.direction({"oneway":"alternating"}))

    def test_exact_osm_ids_directions_restrictions_and_release_parts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            db=root/"graph.sqlite"
            b=uk.Builder(db)
            p1=(10, 52.00,-1.00)
            p2=(11, 52.001,-1.00)
            p3=(12, 52.002,-1.00)
            p4=(13, 52.001,-0.999)
            b.node(11,p2[1],p2[2],{"place":"town","name":"Testville"})
            b.way(100,{"highway":"residential","name":"First Road"},[p1,p2,p3])
            b.way(101,{"highway":"primary","oneway":"yes","name":"Second Road"},[p2,p4])
            b.way(102,{"highway":"service","access":"private"},[p2,p4])
            b.way(103,{"highway":"residential","motorcar:conditional":"no @ (Mo-Fr 10:00-12:00)"},[p1,p4])
            b.turn({"type":"restriction","restriction":"no_right_turn"},
                   [("from","w",100),("via","n",11),("to","w",101)])
            b.turn({"type":"restriction","restriction":"unexpected_kind"},
                   [("from","w",101),("via","n",13),("to","w",100)])
            stats=b.finish("uk-map-20261122T084645Z-9013a4487fa6","0"*64,min_edges=1)
            self.assertEqual(stats["edges"],5)
            with sqlite3.connect(db) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM restrictions").fetchone()[0],1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM blocked_ways").fetchone()[0],1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM places").fetchone()[0],1)
                self.assertEqual(conn.execute("SELECT name FROM places").fetchone()[0],"Testville")
                names={row[0] for row in conn.execute("SELECT DISTINCT name FROM edges")}
                self.assertEqual(names,{"First Road","Second Road"})
                self.assertEqual(conn.execute("SELECT value FROM meta WHERE key='format'").fetchone()[0],uk.FORMAT)
            output=root/"out"
            manifest=uk.publish(db,output,"uk-map-20261122T084645Z-9013a4487fa6",
                                "0"*64,stats,part_bytes=100)
            self.assertGreater(len(manifest["parts"]),1)
            self.assertEqual(manifest["builder_sha256"],uk.digest(Path(uk.__file__)))
            parts=b"".join((output/p["name"]).read_bytes() for p in manifest["parts"])
            self.assertEqual(hashlib.sha256(parts).hexdigest(),manifest["gzip_sha256"])
            self.assertEqual(hashlib.sha256(gzip.decompress(parts)).hexdigest(),
                             manifest["database_sha256"])
            self.assertFalse((output/"uk-routing.sqlite.gz").exists())

    def test_via_way_turn_restrictions_are_modelled_per_junction(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=uk.Builder(Path(tmp)/"graph.sqlite")
            # main road 300 (nodes 30-31-32-33) with a short connector 301 from node 31 to a side road 302 at node 34
            n=[(30,52.000,-1.000),(31,52.001,-1.000),(32,52.002,-1.000),(33,52.003,-1.000),(34,52.001,-0.9997)]
            b.way(300,{"highway":"primary","name":"Main"},[n[0],n[1],n[2],n[3]])
            b.way(301,{"highway":"residential"},[n[1],n[4]])
            b.way(302,{"highway":"residential"},[n[4],(35,52.002,-0.9997)])
            b.way(303,{"highway":"residential"},[n[2],(36,52.002,-0.999)])
            # a no_u_turn that runs through the connector, and an only_left_turn with the connector as via way
            b.turn({"type":"restriction","restriction":"no_u_turn"},
                   [("from","w",300),("via","w",301),("to","w",302)])
            b.turn({"type":"restriction","restriction":"only_left_turn"},
                   [("from","w",303),("via","n",32),("via","w",300),("to","w",302)])
            b.finish("uk-map-20261122T084645Z-9013a4487fa6","0"*64,min_edges=1)
            with sqlite3.connect(Path(tmp)/"graph.sqlite") as conn:
                rules=set(conn.execute("SELECT via,from_way,to_way,policy FROM restrictions"))
                blocked={r[0] for r in conn.execute("SELECT id FROM blocked_ways")}
        # no_u_turn: only the move from Main into the connector at node 31 is banned; Main itself stays usable
        self.assertIn((31,300,301,1),rules)
        self.assertNotIn(300,blocked)
        # only_left_turn via Main: at node 32 the road 303 may only go onto Main
        self.assertIn((32,303,300,2),rules)
        self.assertNotIn(303,blocked)

    def test_via_way_turn_without_a_junction_keeps_the_road_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=uk.Builder(Path(tmp)/"graph.sqlite")
            b.way(400,{"highway":"residential"},[(40,52.0,-1.0),(41,52.001,-1.0)])
            b.way(401,{"highway":"residential"},[(42,52.01,-1.0),(43,52.011,-1.0)])  # not connected to 400
            b.way(402,{"highway":"residential"},[(45,52.02,-1.0),(46,52.021,-1.0)])
            b.turn({"type":"restriction","restriction":"no_right_turn"},
                   [("from","w",400),("via","w",401),("to","w",402)])
            b.finish("uk-map-20261122T084645Z-9013a4487fa6","0"*64,min_edges=1)
            with sqlite3.connect(Path(tmp)/"graph.sqlite") as conn:
                self.assertEqual({r[0] for r in conn.execute("SELECT id FROM blocked_ways")},{400})
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM restrictions").fetchone()[0],0)

    def test_via_way_turn_through_a_road_cars_cannot_use_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=uk.Builder(Path(tmp)/"graph.sqlite")
            b.way(500,{"highway":"residential"},[(50,52.0,-1.0),(51,52.001,-1.0)])
            b.way(501,{"highway":"footway"},[(51,52.001,-1.0),(52,52.001,-0.999)])
            b.way(502,{"highway":"residential"},[(52,52.001,-0.999),(53,52.002,-0.999)])
            b.turn({"type":"restriction","restriction":"no_u_turn"},
                   [("from","w",500),("via","w",501),("to","w",502)])
            stats=b.finish("uk-map-20261122T084645Z-9013a4487fa6","0"*64,min_edges=1)
            with sqlite3.connect(Path(tmp)/"graph.sqlite") as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM blocked_ways").fetchone()[0],0)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM restrictions").fetchone()[0],0)
        self.assertEqual(stats["via_way_turn_not_drivable"],1)

    def test_u_turn_between_two_roads_only_where_it_really_turns_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=uk.Builder(Path(tmp)/"graph.sqlite")
            # dual carriageway: 600 comes in northwards to node 61, 601 goes back south (a real U-turn)
            b.way(600,{"highway":"primary","oneway":"yes"},[(60,52.000,-1.0000),(61,52.001,-1.0000)])
            b.way(601,{"highway":"primary","oneway":"yes"},[(61,52.001,-1.0000),(62,52.000,-1.0002)])
            # one road split in two ways: 610 -> 611 carry straight on, but mapped with a no_u_turn all the same
            b.way(610,{"highway":"secondary","oneway":"yes"},[(70,52.000,-1.1000),(71,52.001,-1.1000)])
            b.way(611,{"highway":"secondary","oneway":"yes"},[(71,52.001,-1.1000),(72,52.002,-1.1000)])
            b.turn({"type":"restriction","restriction":"no_u_turn"},[("from","w",600),("via","n",61),("to","w",601)])
            b.turn({"type":"restriction","restriction":"no_u_turn"},[("from","w",610),("via","n",71),("to","w",611)])
            b.turn({"type":"restriction","restriction":"no_u_turn"},[("from","w",602),("via","n",61),("to","w",602)])
            b.way(602,{"highway":"primary"},[(61,52.001,-1.0),(63,52.002,-1.0)])
            b.finish("uk-map-20261122T084645Z-9013a4487fa6","0"*64,min_edges=1)
            with sqlite3.connect(Path(tmp)/"graph.sqlite") as conn:
                rules=set(conn.execute("SELECT via,from_way,to_way,policy FROM restrictions"))
        self.assertIn((61,600,601,1),rules)         # turns back: banned like any other turn
        self.assertNotIn((71,610,611,1),rules)      # straight on: the road stays connected
        self.assertIn((61,602,602,3),rules)         # same road: still the U-turn policy

    def test_no_turn_through_a_connector_bans_the_hop_that_harms_fewer_routes(self):
        def rules(extra_exit):
            with tempfile.TemporaryDirectory() as tmp:
                b=uk.Builder(Path(tmp)/"graph.sqlite")
                b.way(700,{"highway":"residential"},[(70,52.0,-1.0),(71,52.001,-1.0)])           # first road
                b.way(701,{"highway":"residential"},[(71,52.001,-1.0),(72,52.001,-0.9997)])      # connector
                b.way(702,{"highway":"residential"},[(72,52.001,-0.9997),(73,52.002,-0.9997)])   # last road
                if extra_exit:
                    b.way(703,{"highway":"residential"},[(72,52.001,-0.9997),(74,52.0,-0.9995)]) # another way out
                else:
                    b.way(703,{"highway":"residential"},[(71,52.001,-1.0),(74,52.0,-0.9995)])    # another way in
                b.turn({"type":"restriction","restriction":"no_left_turn"},
                       [("from","w",700),("via","w",701),("to","w",702)])
                b.finish("uk-map-20261122T084645Z-9013a4487fa6","0"*64,min_edges=1)
                with sqlite3.connect(Path(tmp)/"graph.sqlite") as conn:
                    return set(conn.execute("SELECT via,from_way,to_way,policy FROM restrictions"))
        # the connector has another way out: banning the first hop would cut that, so the last hop is banned
        self.assertEqual(rules(True),{(72,701,702,1)})
        # the connector has another way in: banning the last hop would cut that, so the first hop is banned
        self.assertEqual(rules(False),{(71,700,701,1)})

    def test_via_way_ban_never_cuts_a_move_that_an_only_rule_allows(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=uk.Builder(Path(tmp)/"graph.sqlite")
            b.way(800,{"highway":"secondary","oneway":"yes"},[(80,52.0,-1.0),(81,52.001,-1.0)])
            b.way(801,{"highway":"primary"},[(81,52.001,-1.0),(82,52.001,-0.9997)])
            b.way(802,{"highway":"secondary","oneway":"yes"},[(82,52.001,-0.9997),(83,52.0,-0.9997)])
            b.turn({"type":"restriction","restriction":"only_right_turn"},[("from","w",800),("via","n",81),("to","w",801)])
            b.turn({"type":"restriction","restriction":"no_u_turn"},[("from","w",800),("via","w",801),("to","w",802)])
            b.finish("uk-map-20261122T084645Z-9013a4487fa6","0"*64,min_edges=1)
            with sqlite3.connect(Path(tmp)/"graph.sqlite") as conn:
                rules=set(conn.execute("SELECT via,from_way,to_way,policy FROM restrictions"))
        self.assertNotIn((81,800,801,1),rules)
        self.assertIn((82,801,802,1),rules)   # the other hop of the manoeuvre is banned instead

    def test_turn_ban_without_a_to_road_bans_only_that_direction(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=uk.Builder(Path(tmp)/"graph.sqlite")
            # slip road 900 comes north to node 91; leaves: 901 left (west), 902 straight on, 903 right (east)
            b.way(900,{"highway":"motorway_link","oneway":"yes"},[(90,52.000,-1.0),(91,52.001,-1.0)])
            b.way(901,{"highway":"primary"},[(91,52.001,-1.0),(92,52.001,-1.001)])
            b.way(902,{"highway":"primary"},[(91,52.001,-1.0),(93,52.002,-1.0)])
            b.way(903,{"highway":"primary"},[(91,52.001,-1.0),(94,52.001,-0.999)])
            b.turn({"type":"restriction","restriction":"no_left_turn"},[("from","w",900),("via","n",91)])
            b.finish("uk-map-20261122T084645Z-9013a4487fa6","0"*64,min_edges=1)
            with sqlite3.connect(Path(tmp)/"graph.sqlite") as conn:
                rules=set(conn.execute("SELECT via,from_way,to_way,policy FROM restrictions"))
                blocked=conn.execute("SELECT COUNT(*) FROM blocked_ways").fetchone()[0]
        self.assertEqual(rules,{(91,900,901,1)})
        self.assertEqual(blocked,0)

    def test_non_car_conditional_tags_do_not_remove_a_road(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=uk.Builder(Path(tmp)/"graph.sqlite")
            p1=(20, 52.000,-1.00)
            p2=(21, 52.001,-1.00)
            p3=(22, 52.002,-1.00)
            # A lorry-weight rule says nothing about cars: this road must stay routable.
            b.way(200,{"highway":"residential","name":"Lorry Rule Road","maxweightrating:goods:conditional":"none @ destination"},[p1,p2])
            # A car rule makes the road unroutable (kept conservative).
            b.way(201,{"highway":"residential","name":"Car Rule Road","motor_vehicle:conditional":"no @ (Mo-Fr 07:00-09:00)"},[p2,p3])
            stats=b.finish("uk-map-20261122T084645Z-9013a4487fa6","0"*64,min_edges=1)
            self.assertEqual(stats["edges"],2)
            self.assertEqual(stats["excluded_conditional_access_or_direction"],1)

    def test_driveway_without_explicit_access_is_kept_and_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=uk.Builder(Path(tmp)/"graph.sqlite")
            p1=(30, 52.000,-1.00)
            p2=(31, 52.001,-1.00)
            p3=(32, 52.002,-1.00)
            p4=(33, 52.001,-0.999)
            b.way(300,{"highway":"primary","name":"Main Road"},[p1,p2,p3])
            # A private driveway with no access tag stays in the graph, flagged: a route may use it only as its first or
            # last leg (the router enforces this; see driveway_legs_allowed).
            b.way(301,{"highway":"service","service":"driveway","oneway":"yes"},[p2,p4])
            # A driveway that says explicitly that cars may use it is an ordinary car road.
            b.way(302,{"highway":"service","service":"driveway","oneway":"yes","access":"yes"},[p3,p4])
            stats=b.finish("uk-map-20261122T084645Z-9013a4487fa6","0"*64,min_edges=1)
            with sqlite3.connect(Path(tmp)/"graph.sqlite") as conn:
                flags={row[0]:row[1] for row in conn.execute("SELECT way,flags FROM edges")}
            self.assertEqual(set(flags),{300,301,302})
            self.assertTrue(flags[301] & uk.DRIVEWAY_FLAG)
            self.assertFalse(flags[300] & uk.DRIVEWAY_FLAG)
            self.assertFalse(flags[302] & uk.DRIVEWAY_FLAG)
            self.assertEqual(stats["driveway_without_explicit_access"],1)

    def test_driveway_edge_only_as_first_or_last_leg(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=uk.Builder(Path(tmp)/"graph.sqlite")
            p1=(40, 52.000,-1.00)
            p2=(41, 52.001,-1.00)
            p3=(42, 52.001,-0.999)
            p4=(43, 52.001,-0.998)
            b.way(400,{"highway":"primary","oneway":"yes","name":"Before Road"},[p1,p2])
            b.way(401,{"highway":"service","service":"driveway","oneway":"yes"},[p2,p3])
            b.way(402,{"highway":"primary","oneway":"yes","name":"After Road"},[p3,p4])
            b.finish("uk-map-20261122T084645Z-9013a4487fa6","0"*64,min_edges=1)
            with sqlite3.connect(Path(tmp)/"graph.sqlite") as conn:
                rows={row[0]:(row[1],row[2]) for row in conn.execute("SELECT way,id,flags FROM edges")}
            self.assertTrue(rows[401][1] & uk.DRIVEWAY_FLAG)
            flag = {way: rows[way][1] for way in rows}
            # Road, driveway, road: the driveway would be a through connector, so the route is refused.
            self.assertFalse(uk.driveway_legs_allowed([flag[400], flag[401], flag[402]]))
            # Starting on the driveway, or ending on it, is allowed.
            self.assertTrue(uk.driveway_legs_allowed([flag[401], flag[402]]))
            self.assertTrue(uk.driveway_legs_allowed([flag[400], flag[401]]))
            self.assertTrue(uk.driveway_legs_allowed([flag[400], flag[402]]))

    def test_car_conditional_keys(self):
        self.assertTrue(uk.car_conditional({"access:conditional":"no @ (Mo-Fr)"}))
        self.assertTrue(uk.car_conditional({"motor_vehicle:forward:conditional":"no @ (Sa)"}))
        self.assertTrue(uk.car_conditional({"oneway:conditional":"yes @ (07:00-09:00)"}))
        self.assertTrue(uk.car_conditional({"motorcar:conditional":"no @ wet"}))
        self.assertFalse(uk.car_conditional({"maxweightrating:goods:conditional":"none @ destination"}))
        self.assertFalse(uk.car_conditional({"maxweightrating:hgv:conditional":"none @ destination"}))
        self.assertFalse(uk.car_conditional({"maxweight:conditional":"7.5 @ (Mo-Su)"}))
        self.assertFalse(uk.car_conditional({"bicycle:conditional":"no @ (Mo-Fr)"}))
        self.assertFalse(uk.car_conditional({"maxspeed:conditional":"20 mph @ (school)"}))
        self.assertFalse(uk.car_conditional({"highway":"residential"}))

    def test_unknown_road_access_refuses_routing(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=uk.Builder(Path(tmp)/"graph.db")
            refs=[(1,53,-2),(2,53.001,-2)]
            b.way(1,{"highway":"residential","oneway":"reversible"},refs)
            b.way(2,{"highway":"residential","motorcar":"restricted"},refs)
            self.assertEqual(b.next_edge,0)
            with self.assertRaises(ValueError):
                b.finish("test","0"*64)
            b.db.close()


if __name__=="__main__":
    unittest.main()
